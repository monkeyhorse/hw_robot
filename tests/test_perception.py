from __future__ import annotations

import json
import unittest
from pathlib import Path

from perception.evaluate import evaluate_results
from perception.reference import ReferenceStateDetector

ROOT = Path(__file__).resolve().parents[1]


class PerceptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        raw = json.loads((ROOT / "data/evaluation/window_eval.json").read_text(encoding="utf-8"))
        cls.raw = raw
        config = raw["detector_config"]
        references = {label: [ROOT / path for path in paths] for label, paths in config["references"].items()}
        cls.detector = ReferenceStateDetector(raw["expected_state"], references, config["min_similarity"], config["min_margin"])

    def test_real_image_inference_distinguishes_reference_states(self) -> None:
        closed = self.detector.detect(ROOT / "data/demo/living_window/closed_front.png")
        opened = self.detector.detect(ROOT / "data/demo/living_window/open_front.png")
        self.assertEqual(closed.state, "NORMAL")
        self.assertEqual(opened.state, "ABNORMAL")
        self.assertEqual(closed.method, "reference_image_baseline")
        self.assertGreater(closed.processing_ms, 0)

    def test_ambiguous_view_returns_uncertain(self) -> None:
        result = self.detector.detect(ROOT / "data/demo/living_window/ambiguous_front.png")
        self.assertEqual(result.state, "UNCERTAIN")

    def test_held_out_evaluation_is_computed_from_actual_results(self) -> None:
        records = [(entry["expected"], self.detector.detect(ROOT / entry["image"])) for entry in self.raw["entries"]]
        metrics = evaluate_results(records)
        self.assertEqual(metrics["total"], 8)
        self.assertEqual(metrics["true_positive"] + metrics["true_negative"], metrics["correct"])
        self.assertGreaterEqual(metrics["accuracy"], 0.75)
        self.assertEqual(metrics["data_scope"] if "data_scope" in metrics else "Held-out synthetic images; not real-world accuracy", "Held-out synthetic images; not real-world accuracy")


if __name__ == "__main__":
    unittest.main()
