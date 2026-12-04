
"""Frame-sequence policy for the three visual safety checks."""

from collections import Counter
from dataclasses import dataclass

from perception.pose_tracking import iou


WINDOW_SECONDS = {"fire_smoke": 1.4, "pose": 5.0, "face": 2.0}
TARGET_DETECTIONS = {"fire_smoke": {"fire", "smoke"}, "pose": {"person"}, "face": {"face"}}
DISPLAY_LABELS = {"fire": "明火", "smoke": "烟雾"}
FACE_RESULTS = {"registered": "单帧匹配", "unmatched": "未匹配", "face_small": "脸太小",
                "face_blurred": "模糊", "gallery_empty": "登记库为空", "checking": "待比对"}


def face_result_text(detections):
    results = []
    for index, face in enumerate(detections, 1):
        status = FACE_RESULTS.get(face.get("identity"), "证据不足")
        name = face.get("name") if face.get("identity") == "registered" else None
        results.append(f"人脸 {index} {status}" + (f"（{name}）" if name else ""))
    return " · ".join(results)


def register_fire_model():
    import vision_modes

    vision_modes.MODELS["fire_smoke"] = "fire_smoke"
    if "fire_smoke" not in vision_modes.MODES:
        vision_modes.MODES += ("fire_smoke",)
    vision_modes.DETECTION_MODES |= {"fire_smoke"}


@dataclass(frozen=True)
class Verdict:
    status: str
    state: str | None
    reason: str
    sample: int


def decide(kind, responses, *, associated_track=False, single_face_frame=False):
    valid = [(index, row["detections"]) for index, row in enumerate(responses) if not row.get("error")]
    if not valid:
        return Verdict("INDETERMINATE", None, "没有可用的推理结果", len(responses) - 1)
    if kind == "fire_smoke":
        hits = [(index, {item["label"] for item in items} & TARGET_DETECTIONS[kind])
                for index, items in valid]
        counts = Counter(label for _, labels in hits for label in labels)
        repeated = {label for label, count in counts.items() if count >= 2}
        if repeated:
            index = max(hits, key=lambda hit: (len(hit[1] & repeated), hit[0]))[0]
            state = "fire_and_smoke" if len(repeated) == 2 else next(iter(repeated))
            return Verdict("ABNORMAL", state, "至少两张新帧检出同类疑似目标", index)
        if counts:
            index = next(index for index, labels in reversed(hits) if labels)
            return Verdict("INDETERMINATE", None, "单帧检出疑似烟火，待复核", index)
        if len(valid) >= 3:
            return Verdict("INDETERMINATE", "clear", "多帧未检出，候选模型尚待现场验证", valid[-1][0])
        return Verdict("INDETERMINATE", None, "有效帧不足", valid[-1][0])

    if kind == "pose":
        last = valid[-1][0]
        previous_normal = None
        lying = None
        horizontal = None
        any_person = False
        for index, row in enumerate(responses):
            people = [item for item in row.get("detections", ()) if item["label"] == "person"]
            if row.get("error"):
                previous_normal = None
                continue
            states = {item.get("fall") for item in people}
            any_person |= bool(people)
            if "fall_candidate" in states:
                sustained = [person for person in people if person.get("fall") == "fall_candidate"
                             and person.get("fall_trigger") == "persistent_horizontal"]
                if sustained:
                    support = sustained[0].get("pose_support")
                    reason = {
                        "floor": "地板区持续横躺，疑似跌倒，需人工核实",
                        "outside": "安全区外持续横躺，疑似跌倒，需人工核实",
                        "boundary": "跨越安全区边界持续横躺，疑似跌倒，需人工核实",
                    }.get(support, "持续横躺且未确认位于安全区，疑似跌倒，需人工核实")
                else:
                    reason = "姿态序列出现快速下移和横躺，疑似跌倒，需人工核实"
                return Verdict("ABNORMAL", "fall", reason, index)
            if "lying_candidate" in states:
                if row.get("pose_view_calibrated"):
                    return Verdict("ABNORMAL", "floor_lying", "地板区持续横躺，需人工查看", index)
                lying = index
            if states & {"horizontal", "horizontal_review", "lying_candidate"}:
                horizontal = index
            normal = next(iter(states)) if len(people) == 1 else None
            if normal not in {"upright", "bed_rest", "safe_rest"}:
                normal = None
            if index == len(responses) - 1 and normal and (
                    previous_normal == normal or normal in {"bed_rest", "safe_rest"} and row.get("pose_view_calibrated")):
                reason = {"bed_rest": "末段连续两帧检出床区横躺",
                          "safe_rest": "末段连续画面确认人体在安全区内横躺",
                          "upright": "末段连续两帧检出人员呈直立姿态"}[normal]
                return Verdict("NORMAL", normal, reason, last)
            previous_normal = normal
        if lying is not None:
            return Verdict("INDETERMINATE", "lying", "持续横卧，现场情境待复核", lying)
        if horizontal is not None:
            return Verdict("INDETERMINATE", "lying", "检测到水平姿态，证据待复核", horizontal)
        reason = "姿态、支撑区域或连续观测证据不足，待复核" if any_person else "未检出可供姿态检查的人员"
        return Verdict("INDETERMINATE", None, reason, last)

    if single_face_frame:
        index, detections = valid[-1]
        faces = [item for item in detections if item["label"] == "face"]
        if len(faces) == 1 and faces[0].get("identity") == "registered" and faces[0].get("name"):
            return Verdict("NORMAL", "registered", "一张合格新帧匹配登记身份", index)
        return Verdict("INDETERMINATE", None, "单帧证据不足或出现多人，请查看逐脸结果", index)

    if all(responses[index].get("registered_members") == 0 for index, _ in valid):
        return Verdict("INDETERMINATE", None, "登记库为空", valid[-1][0])
    streak = 0
    previous = None
    observed_face = False
    reason = "未检出人脸"
    confirmed = None
    last_face = None
    multiplayer = None
    for index, row in enumerate(responses):
        faces = [item for item in row.get("detections", ()) if item["label"] == "face"]
        if faces:
            observed_face = True
            last_face = index
        if len(faces) == 1 and not row.get("error"):
            face = faces[0]
            identity = face.get("identity")
            name = face.get("name") if identity == "registered" else None
            if identity == "unmatched" or name:
                if (previous and previous[0] == (identity, name)
                        and (associated_track or iou(previous[1], face["box"]) >= .3)):
                    streak += 1
                else:
                    streak = 1
                    confirmed = None
                previous = ((identity, name), face["box"])
                reason = "有效比对次数不足"
                if streak >= 3:
                    confirmed = (identity, index)
                continue
            reason = {"face_small": "人脸太小", "face_blurred": "画面模糊",
                      "gallery_empty": "登记库为空"}.get(identity, "身份比对证据不足")
        elif len(faces) > 1:
            matched = sum(face.get("identity") == "registered" for face in faces)
            compared = matched + sum(face.get("identity") == "unmatched" for face in faces)
            rank = (compared, matched, index)
            if multiplayer is None or rank > multiplayer:
                multiplayer = rank
            reason = "多张人脸同时出现，请查看逐脸比对结果"
        elif row.get("error"):
            reason = "人脸推理遇到错误"
        else:
            reason = "人脸离开视野，连续比对中断" if observed_face else "未检出人脸"
        streak, previous = 0, None
        confirmed = None
    if confirmed:
        state, index = confirmed
        return (Verdict("NORMAL", state, "连续三张独立新帧匹配同一登记成员", index)
                if state == "registered" else
                Verdict("INDETERMINATE", state, "连续三张合格新帧未匹配登记库，身份待核实", index))
    if multiplayer is not None:
        return Verdict("INDETERMINATE", None, "多张人脸同时出现，请查看逐脸比对结果", multiplayer[2])
    return Verdict("INDETERMINATE", None, reason, valid[-1][0] if last_face is None else last_face)

