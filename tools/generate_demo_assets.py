from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def canvas(seed: int) -> tuple[np.ndarray, np.random.Generator]:
    rng = np.random.default_rng(seed)
    image = np.full((360, 640, 3), (224, 226, 229), dtype=np.uint8)
    image[:] = np.clip(image.astype(np.int16) + rng.integers(-8, 9, 3), 0, 255)
    cv2.rectangle(image, (0, 315), (640, 360), (150, 157, 164), -1)
    return image, rng


def finish(image: np.ndarray, seed: int, label: str) -> np.ndarray:
    rng = np.random.default_rng(seed + 991)
    noise = rng.normal(0, 1.3, image.shape).astype(np.int16)
    image = np.clip(image.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    cv2.putText(image, f"SYNTHETIC TEST - {label}", (14, 344), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (45, 50, 60), 1, cv2.LINE_AA)
    return image


def window(state: str, seed: int, view: str = "front") -> np.ndarray:
    image, rng = canvas(seed)
    dx = int(rng.integers(-8, 9)) + (18 if view == "side" else 0)
    x1, y1, x2, y2 = 170 + dx, 55, 470 + dx, 280
    cv2.rectangle(image, (x1 - 12, y1 - 12), (x2 + 12, y2 + 12), (70, 76, 84), -1)
    if state == "closed":
        cv2.rectangle(image, (x1, y1), (x2, y2), (192, 218, 235), -1)
        cv2.rectangle(image, ((x1+x2)//2-7, y1), ((x1+x2)//2+7, y2), (70, 76, 84), -1)
        cv2.rectangle(image, (x1, (y1+y2)//2-6), (x2, (y1+y2)//2+6), (70, 76, 84), -1)
        cv2.line(image, (x1+25, y1+20), (x1+90, y1+5), (225, 239, 247), 8)
    else:
        cv2.rectangle(image, (x1, y1), (x2, y2), (48, 55, 65), -1)
        cv2.rectangle(image, (x1+20, y1+18), ((x1+x2)//2-12, y2-18), (186, 215, 233), -1)
        cv2.line(image, ((x1+x2)//2, y1), (x2-35, y2), (83, 91, 102), 18)
        cv2.line(image, (x2-35, y2), (x2-12, y1+22), (186, 215, 233), 14)
    return finish(image, seed, f"WINDOW {state.upper()} {view.upper()}")


def lamp(state: str, seed: int, view: str = "front") -> np.ndarray:
    image, _ = canvas(seed)
    center = (330 if view == "front" else 350, 165)
    if state == "on":
        glow = np.zeros_like(image)
        cv2.circle(glow, center, 125, (70, 220, 250), -1)
        image = cv2.addWeighted(image, 0.55, glow, 0.45, 0)
        bulb = (80, 235, 255)
    else:
        bulb = (95, 102, 112)
    cv2.rectangle(image, (315, 40), (325, 100), (55, 58, 65), -1)
    cv2.circle(image, center, 65, bulb, -1)
    cv2.circle(image, center, 65, (55, 60, 68), 5)
    cv2.rectangle(image, (300, 225), (340, 245), (65, 70, 78), -1)
    return finish(image, seed, f"LAMP {state.upper()} {view.upper()}")


def door(state: str, seed: int, view: str = "front") -> np.ndarray:
    image, _ = canvas(seed)
    x = 230 if view == "front" else 250
    cv2.rectangle(image, (x-18, 38), (x+198, 315), (62, 66, 73), -1)
    if state == "closed":
        cv2.rectangle(image, (x, 55), (x+180, 315), (104, 116, 133), -1)
        cv2.rectangle(image, (x+20, 80), (x+160, 170), (125, 138, 153), 4)
        cv2.circle(image, (x+145, 205), 8, (45, 52, 60), -1)
    else:
        cv2.rectangle(image, (x, 55), (x+180, 315), (42, 47, 55), -1)
        cv2.polylines(image, [np.array([(x+20,65),(x+125,90),(x+125,295),(x+20,315)])], True, (112, 125, 140), 14)
        cv2.circle(image, (x+110, 205), 7, (45, 52, 60), -1)
    return finish(image, seed, f"DOOR {state.upper()} {view.upper()}")


def save(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(path), image):
        raise RuntimeError(f"Could not write {path}")


def main() -> None:
    specs = {
        "living_window": (window, "closed", "open"),
        "kitchen_lamp": (lamp, "off", "on"),
        "bedroom_door": (door, "closed", "open"),
    }
    references: dict[str, dict[str, list[str]]] = {}
    for name, (draw, normal, abnormal) in specs.items():
        references[name] = {normal: [], abnormal: []}
        for index, state in enumerate((normal, abnormal)):
            for sample in range(3):
                rel = Path("data/reference") / name / f"{state}_{sample}.png"
                save(ROOT / rel, draw(state, 1000 + sample + index * 50))
                references[name][state].append(rel.as_posix())
        # Primary/review normal assets and separate abnormal assets.
        for state in (normal, abnormal):
            save(ROOT / "data/demo" / name / f"{state}_front.png", draw(state, 2000 + index, "front"))
            save(ROOT / "data/demo" / name / f"{state}_side.png", draw(state, 2100 + index, "side"))
        # Evaluation assets use different seeds from references.
        for state in (normal, abnormal):
            for sample in range(4):
                save(ROOT / "data/evaluation/images" / name / f"{state}_{sample}.png", draw(state, 4000 + sample + index * 100))

    closed = cv2.imread(str(ROOT / "data/demo/living_window/closed_front.png"))
    opened = cv2.imread(str(ROOT / "data/demo/living_window/open_front.png"))
    ambiguous = cv2.addWeighted(closed, 0.52, opened, 0.48, 0)
    save(ROOT / "data/demo/living_window/ambiguous_front.png", ambiguous)

    grid = {
        "rows": [
            "##############",
            "#............#",
            "#............#",
            "#..####......#",
            "#............#",
            "#.....#####..#",
            "#............#",
            "#............#",
            "#............#",
            "##############",
        ],
        "start": [1, 8],
        "scenarios": {
            "obstacle_recovery": {
                "dynamic_obstacles": [{"cell": [3, 6], "trigger_step": 2}]
            }
        },
    }

    def ref_config(name: str) -> dict:
        return {"references": references[name], "min_similarity": 0.45, "min_margin": 0.025, "review_below": 0.8}

    points = [
        {
            "point_id": "living_window", "room": "living_room", "target_type": "window",
            "pose": {"x": 3, "y": 2, "yaw": 0}, "review_pose": {"x": 5, "y": 2, "yaw": 0.3},
            "sample_image": "data/demo/living_window/closed_front.png", "review_sample_image": "data/demo/living_window/closed_side.png",
            "detector": "reference_state", "expected_state": "closed", "detector_config": ref_config("living_window"),
            "scenario_images": {
                "anomaly_review": {"primary": "data/demo/living_window/ambiguous_front.png", "review": "data/demo/living_window/open_side.png"}
            },
        },
        {
            "point_id": "kitchen_lamp", "room": "kitchen", "target_type": "lamp",
            "pose": {"x": 10, "y": 2, "yaw": 0}, "review_pose": {"x": 9, "y": 2, "yaw": -0.3},
            "sample_image": "data/demo/kitchen_lamp/off_front.png", "review_sample_image": "data/demo/kitchen_lamp/off_side.png",
            "detector": "reference_state", "expected_state": "off", "detector_config": ref_config("kitchen_lamp"),
            "scenario_images": {
                "anomaly_review": {"primary": "data/demo/kitchen_lamp/on_front.png", "review": "data/demo/kitchen_lamp/on_side.png"}
            },
        },
        {
            "point_id": "bedroom_door", "room": "bedroom", "target_type": "door",
            "pose": {"x": 10, "y": 7, "yaw": 0}, "review_pose": {"x": 8, "y": 7, "yaw": 0.2},
            "sample_image": "data/demo/bedroom_door/closed_front.png", "review_sample_image": "data/demo/bedroom_door/closed_side.png",
            "detector": "reference_state", "expected_state": "closed", "detector_config": ref_config("bedroom_door"),
        },
    ]
    points[0]["detector_config"]["min_margin"] = 0.12
    scene = {"scene_id": "home_patrol_synthetic_v2", "grid": grid, "points": points}
    (ROOT / "configs/scene_home_demo.json").write_text(json.dumps(scene, ensure_ascii=False, indent=2), encoding="utf-8")

    evaluation = {
        "expected_state": "closed",
        "detector_config": dict(ref_config("living_window"), min_margin=0.12),
        "entries": [],
    }
    for state in ("closed", "open"):
        for sample in range(4):
            evaluation["entries"].append({
                "image": f"data/evaluation/images/living_window/{state}_{sample}.png",
                "expected": "normal" if state == "closed" else "open",
            })
    (ROOT / "data/evaluation/window_eval.json").write_text(json.dumps(evaluation, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Generated synthetic assets, scene configuration and held-out evaluation set")


if __name__ == "__main__":
    main()
