"""Private HTTP transport for enrollment photos taken on the phone."""

import json
import re
from secrets import compare_digest
from threading import Event, Lock
from time import monotonic

from .mobile_face_jpeg import MAX_BASE64_CHARS


FACES_PATH = "/api/mobile/faces"
_KEY = re.compile(r"[A-Za-z0-9_-]{32,128}")
_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_UTC_TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_ANGLES = ("front", "left", "right")
_MAX_CONTROL_BODY = 4096
_MAX_BODY = MAX_BASE64_CHARS + _MAX_CONTROL_BODY
_UPLOAD_SECONDS = 15
_CORE_ERRORS = {
    "angle_already_captured", "angle_order", "camera_busy", "capture_failed", "capture_unavailable",
    "confirmation_required", "consent_required", "duplicate_name", "duplicate_sample", "frame_unavailable",
    "gallery_full", "gallery_unavailable", "incomplete", "invalid_angle", "invalid_name", "invalid_request",
    "low_quality", "member_full", "member_not_found", "other_member", "person_mismatch", "request_conflict",
    "invalid_image", "upgrade_required", "revision_conflict", "session_active", "session_expired", "stale_frame",
}


def _error(code, message):
    return {"ok": False, "code": code, "error": message}


def _authorized(handler, bridge):
    if len(handler.headers.get_all("Host", [])) != 1 or not handler.trusted_host():
        return False
    values = handler.headers.get_all("X-Homeguard-Operations", [])
    manual = getattr(bridge, "manual_drive", None)
    key = getattr(manual, "key", None)
    if len(values) != 1 or not key or not _KEY.fullmatch(values[0]):
        return False
    if not compare_digest(values[0].encode("ascii"), key):
        return False
    site = "http://" + handler.headers["Host"]
    origin = handler.headers.get("Origin")
    same_origin = origin == site or (origin is None and (
        handler.headers.get("Sec-Fetch-Site") == "same-origin"
        or handler.headers.get("Referer", "").startswith(site + "/")))
    return bool(getattr(handler, "gateway_peer", None)) or handler.local_drive_source(manual, same_origin)


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _text(value, maximum=128):
    return isinstance(value, str) and 0 < len(value) <= maximum and value.isprintable()


def _valid_command(command):
    if not isinstance(command, dict):
        return False
    action, request_id = command.get("action"), command.get("request_id")
    if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
        return False
    fields = command.keys() - {"action", "request_id"}
    if action == "begin" and command.get("consent") is True:
        if fields == {"name", "consent"}:
            name = command["name"]
            return isinstance(name, str) and _text(name.strip(), 40) and name.isprintable()
        if fields == {"member_id", "revision", "consent"}:
            return _text(command["member_id"]) and _text(command["revision"])
    if action == "delete" and fields == {"member_id", "revision", "confirmed"}:
        return command["confirmed"] is True and _text(command["member_id"]) and _text(command["revision"])
    if action == "capture" and fields in ({"session_id", "angle"}, {"session_id", "angle", "image_jpeg"}):
        return (_text(command["session_id"]) and command["angle"] in _ANGLES
                and ("image_jpeg" not in fields or isinstance(command["image_jpeg"], str)))
    if action in ("save", "cancel") and fields == {"session_id"}:
        return _text(command["session_id"])
    return False


class _BodyTooLarge(ValueError):
    pass


def _read_command(handler):
    lengths = handler.headers.get_all("Content-Length", [])
    if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0])
            or handler.headers.get("Transfer-Encoding") is not None
            or len(handler.headers.get_all("Content-Type", [])) != 1
            or handler.headers.get_content_type() != "application/json"
            or handler.headers.get_content_charset("utf-8") != "utf-8"):
        raise ValueError("invalid JSON headers")
    size = int(lengths[0])
    if size > _MAX_BODY:
        raise _BodyTooLarge
    if size == 0:
        raise ValueError("empty JSON body")
    payload = bytearray()
    deadline = monotonic() + _UPLOAD_SECONDS
    while len(payload) < size:
        chunk = handler.rfile.read1(min(size - len(payload), 65536))
        if not chunk or monotonic() >= deadline:
            raise ValueError("incomplete JSON body")
        payload.extend(chunk)
    command = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique_object)
    if size > _MAX_CONTROL_BODY and not (isinstance(command, dict) and command.get("action") == "capture"):
        raise _BodyTooLarge
    if not _valid_command(command):
        raise ValueError("invalid command")
    return command


def serve_faces(handler, bridge, *, write=False):
    """Keep use of the remote code and dashboard token inside the HTTP handler."""
    if not _authorized(handler, bridge):
        handler.close_connection = True
        handler.json(_error("access_denied", "请检查车机遥控码并刷新局域网连接"), 403)
        return
    if write and (len(handler.headers.get_all("X-Homeguard-Token", [])) != 1
                  or not handler.trusted_token(bridge)):
        handler.close_connection = True
        handler.json(_error("dashboard_token_rejected", "车机连接授权已变化，请刷新后重试"), 403)
        return
    api = bridge.mobile_faces_api
    if write and not api.upload_lock.acquire(blocking=False):
        handler.close_connection = True
        handler.json(_error("busy", "车机正在处理另一项人脸管理请求，请稍后重试"), 503)
        return
    try:
        if handler.path != FACES_PATH or (not write and (
                handler.headers.get_all("Content-Length", []) not in ([], ["0"])
                or handler.headers.get("Transfer-Encoding") is not None)):
            raise ValueError("invalid faces request")
        command = _read_command(handler) if write else None
        if write and command["action"] == "capture" and "image_jpeg" not in command:
            status, result = 409, _error("upgrade_required", "请更新巡检小程序，使用手机前置摄像头录入")
        else:
            status, result = api.request(command)
    except _BodyTooLarge:
        handler.close_connection = True
        status, result = 413, _error("invalid_request", "请求过大，请缩小手机照片后重拍")
    except (ValueError, OSError, RecursionError):
        handler.close_connection = True
        status, result = 400, _error("invalid_request", "人脸管理操作参数无效")
    finally:
        if write:
            api.upload_lock.release()
    handler.json(result, status)


def _checked_text(value, maximum=128):
    if not _text(value, maximum):
        raise ValueError("invalid public enrollment text")
    return value


def _public_sample(sample):
    angle, stamp = sample["angle"], sample["captured_at"]
    return {"angle": angle if angle in _ANGLES else "unknown",
            "captured_at": stamp if isinstance(stamp, str) and _UTC_TIMESTAMP.fullmatch(stamp) else None}


def _public_member(member):
    samples = [_public_sample(row) for row in member["samples"]]
    return {"id": _checked_text(member["id"]), "name": _checked_text(member["name"]), "count": len(samples),
            "revision": _checked_text(member["revision"]), "samples": samples}


def _public_session(session):
    if session is None:
        return None
    member_id, expires_in = session["member_id"], session["expires_in"]
    if type(expires_in) is not int or expires_in < 0:
        raise ValueError("invalid enrollment expiry")
    return {"id": _checked_text(session["id"]), "name": _checked_text(session["name"]),
            "member_id": _checked_text(member_id) if member_id is not None else None,
            "angles": [angle for angle in _ANGLES if angle in session["angles"]], "expires_in": expires_in}


def _public_result(result, command):
    """Use only contract fields. The gallery and raw frame stay in the vehicle process."""
    if result.get("ok") is not True:
        return _public_failure(result)
    payload = {"ok": True}
    if command is None:
        message = result["message"]
        payload.update(members=[_public_member(row) for row in result["members"]],
                       session=_public_session(result["session"]), can_enroll=result["can_enroll"] is True,
                       capture_source="phone_jpeg",
                       message="" if message == "" else _checked_text(message, 160))
    else:
        for field, project in (("member", _public_member), ("session", _public_session), ("member_id", _checked_text)):
            if field in result:
                payload[field] = project(result[field])
        payload["request_id"] = command["request_id"]
    return 200, payload


def _public_failure(result):
    code = result.get("code")
    if not isinstance(code, str) or code not in _CORE_ERRORS:
        return 503, _error("unavailable", "车机暂时无法处理人脸管理，请稍后重试")
    message = result.get("error")
    if not _text(message, 160):
        message = "车机无法完成本次人脸管理操作，请刷新后重试"
    status = {"invalid_request": 400, "invalid_image": 400, "member_not_found": 404, "gallery_unavailable": 503}.get(code, 409)
    return status, _error(code, message)


class MobileFaces:
    """Serialize enrollment and avoid competing with an active inspection."""

    def __init__(self, window, inspection, *, enrollment_factory=None):
        self.pipeline = window.pipeline
        self.inspection = inspection
        self.gallery_panel = getattr(window, "face_gallery", None)
        self.closed = Event()
        self.upload_lock = Lock()
        self.request_lock = Lock()
        self.enrollment = None
        self.enrollment_factory = enrollment_factory

    def _open_enrollment(self):
        factory = self.enrollment_factory
        gallery = getattr(self.gallery_panel, "gallery", None)
        if gallery is None:
            from .face_gallery import Gallery

            models = self.pipeline.models
            gallery = Gallery(models.gallery, models.face_model)
        if factory is None:
            from .mobile_face_gallery import FaceEnrollment

            factory = FaceEnrollment
        return factory(gallery, self.can_enroll)

    def request(self, command):
        if self.closed.is_set():
            return 503, _error("unavailable", "车机人脸登记暂不可用")
        if not self.request_lock.acquire(blocking=False):
            return 503, _error("busy", "车机正在处理人脸管理请求，请稍后重试")
        try:
            if self.closed.is_set():
                return 503, _error("unavailable", "车机人脸登记暂不可用")
            if self.enrollment is None:
                self.enrollment = self._open_enrollment()
            result = self.enrollment.status() if command is None else self.enrollment.execute(command)
            return _public_result(result, command)
        except Exception:
            # Exception details can include local gallery paths or inference internals.
            return 503, _error("unavailable", "车机暂时无法处理人脸管理，请稍后重试")
        finally:
            self.request_lock.release()

    def camera_active(self):
        # joint_web queries this alongside RGB preview demand.
        return False

    def close(self):
        self.closed.set()

    def can_enroll(self):
        return (not self.closed.is_set() and getattr(self.inspection, "worker", None) is None
                and getattr(self.gallery_panel, "worker", None) is None)
