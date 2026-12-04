
"""Local gallery compatible with the existing RKNN recognition mode."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

import cv2
import numpy as np


MAX_TEMPLATES_PER_MEMBER = 10


class Gallery:
    def __init__(self, path, detector_path):
        self.path = Path(path)
        self.detector_path = Path(detector_path)

    def manifest(self):
        path = self.detector_path.with_name("sface.rknn.json")
        return json.loads(path.read_text(encoding="utf-8"))

    def load(self):
        model_sha = self.manifest()["onnx_sha256"]
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"schema": 1, "model_sha256": model_sha, "members": []}
        if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("members"), list):
            raise ValueError("人脸登记库格式异常")
        if data["members"] and data.get("model_sha256") != model_sha:
            raise ValueError("登记库与当前 SFace 模型版本不兼容")
        names, ids = set(), set()
        for member in data["members"]:
            if not isinstance(member, dict):
                raise ValueError("人脸登记记录无效")
            name, member_id = member.get("name"), member.get("id")
            if not isinstance(name, str) or not name.strip() or name in names:
                raise ValueError("登记库存在空姓名或重复姓名")
            if not isinstance(member_id, str) or not member_id or member_id.startswith("legacy:"):
                member_id = f"legacy:{name}"
            if member_id in ids:
                raise ValueError("登记库存在重复记录")
            member["id"] = member_id
            names.add(name)
            ids.add(member_id)
            templates = np.asarray(member.get("templates"), dtype=np.float32)
            if (templates.ndim != 2 or templates.shape[1] != 128 or not len(templates)
                    or not np.isfinite(templates).all()
                    or not np.allclose(np.linalg.norm(templates, axis=1), 1, atol=.02)):
                raise ValueError("登记库存在无效模板")
        data["model_sha256"] = model_sha
        return data

    @contextmanager
    def locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self.path.with_suffix(".lock"), os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(descriptor, "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def save(self, data):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                         prefix=f".{self.path.name}.", delete=False) as pending:
            path = Path(pending.name)
        try:
            with path.open("w", encoding="utf-8") as pending:
                json.dump(data, pending, ensure_ascii=False, allow_nan=False, indent=2)
                pending.flush()
                os.fsync(pending.fileno())
            path.replace(self.path)
        finally:
            path.unlink(missing_ok=True)

    def enroll(self, image, name, *, consent):
        if consent is not True:
            raise ValueError("请先确认本人同意录入")
        name = name.strip()
        if not 1 <= len(name) <= 40 or not name.isprintable():
            raise ValueError("姓名或代号须为 1–40 个可显示字符")
        vector = self.extract(image)
        return self.store_template(name, vector)

    def extract(self, image):
        from rknn_face_identity import SFaceRKNN, align_face
        from rknn_yunet import YuNetRKNN

        detector = YuNetRKNN(self.detector_path)
        try:
            faces = detector.infer(image, .75)["detections"]
        finally:
            detector.close()
        if len(faces) != 1 or faces[0]["confidence"] < .90:
            raise ValueError("请仅保留一张清晰、五官可见的人脸")
        x1, y1, x2, y2 = map(int, faces[0]["box"])
        crop = image[y1:y2, x1:x2]
        if min(x2 - x1, y2 - y1) < 60 or not crop.size:
            raise ValueError("人脸太小，请靠近相机后重试")
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if cv2.Laplacian(gray, cv2.CV_64F).var() < 30:
            raise ValueError("人脸画面模糊，请保持稳定后重试")
        aligned = align_face(image, faces[0]["landmarks"])
        recognizer = SFaceRKNN(self.detector_path.with_name("sface.rknn"), self.manifest())
        try:
            return recognizer.feature(aligned)
        finally:
            recognizer.close()

    def store_template(self, name, vector):
        vector = np.asarray(vector, dtype=np.float32)
        if vector.shape != (128,) or not np.isfinite(vector).all() or abs(np.linalg.norm(vector) - 1) > .02:
            raise ValueError("SFace 模板无效")
        with self.locked():
            data = self.load()
            members = data["members"]
            member = next((row for row in members if row["name"] == name), None)
            other_scores = [float(np.max(np.asarray(row["templates"]) @ vector)) for row in members if row is not member]
            if other_scores and max(other_scores) >= .50:
                raise ValueError("这张脸与库内其他登记记录相似，请核对姓名或代号")
            if member is None:
                if len(members) >= 30:
                    raise ValueError("登记库最多保留 30 人")
                member = {"id": uuid4().hex, "name": name, "role": "adult", "templates": []}
                members.append(member)
            templates = member["templates"]
            if templates and np.max(np.asarray(templates) @ vector) >= .999:
                return len(templates), False
            if len(templates) >= MAX_TEMPLATES_PER_MEMBER:
                raise ValueError(f"每人最多保留 {MAX_TEMPLATES_PER_MEMBER} 个模板")
            templates.append(vector.tolist())
            self.save(data)
            return len(templates), True

    def delete(self, member_id):
        with self.locked():
            data = self.load()
            members = data["members"]
            remaining = [row for row in members if row["id"] != member_id]
            if len(remaining) == len(members):
                raise ValueError("此登记记录已不存在，请刷新后重试")
            data["members"] = remaining
            self.save(data)

