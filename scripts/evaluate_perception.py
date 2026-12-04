from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perception.evaluate import evaluate_results, save_metrics
from perception.reference import ReferenceStateDetector


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate the reference baseline on held-out synthetic images")
    parser.add_argument("--dataset", type=Path, default=ROOT / "data/evaluation/window_eval.json")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/evaluation/perception_metrics.json")
    args = parser.parse_args()
    raw = json.loads(args.dataset.read_text(encoding="utf-8"))
    config = dict(raw["detector_config"])
    references = {
        label: [ROOT / path for path in paths]
        for label, paths in config["references"].items()
    }
    detector = ReferenceStateDetector(
        raw["expected_state"], references,
        config.get("min_similarity", 0.55), config.get("min_margin", 0.025),
    )
    records = [(entry["expected"], detector.detect(ROOT / entry["image"])) for entry in raw["entries"]]
    metrics = evaluate_results(records)
    metrics["dataset"] = str(args.dataset)
    metrics["data_scope"] = "Held-out synthetic images; not real-world accuracy"
    metrics["method"] = "reference_image_baseline"
    save_metrics(metrics, args.output)
    print(json.dumps(metrics, ensure_ascii=False, indent=2))
    print(f"Saved: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
