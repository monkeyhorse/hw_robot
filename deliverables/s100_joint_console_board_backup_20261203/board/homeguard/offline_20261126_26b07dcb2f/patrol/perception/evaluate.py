from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from .base import DetectionResult


def evaluate_results(records: list[tuple[str, DetectionResult]]) -> dict:
    """Compute actual binary normal/abnormal metrics; uncertain counts as errors."""
    if not records:
        raise ValueError("No evaluation records")
    normal = "normal"
    abnormal_labels = {label for label, _ in records} - {normal}
    if len(abnormal_labels) != 1:
        raise ValueError("Evaluation labels must be 'normal' and exactly one abnormal label")
    abnormal = abnormal_labels.pop()
    tp = fp = tn = fn = uncertain = 0
    confusion = Counter()
    for expected, result in records:
        predicted_normal = result.state == "NORMAL"
        predicted_abnormal = result.state == "ABNORMAL"
        if result.state == "UNCERTAIN":
            uncertain += 1
        confusion[(expected, result.state)] += 1
        if expected == abnormal and predicted_abnormal:
            tp += 1
        elif expected == normal and predicted_abnormal:
            fp += 1
        elif expected == normal and predicted_normal:
            tn += 1
        elif expected == abnormal and not predicted_abnormal:
            fn += 1
        elif expected == normal and not predicted_normal:
            fp += 1
    total = len(records)
    correct = tp + tn
    return {
        "total": total,
        "correct": correct,
        "accuracy": round(correct / total, 4),
        "abnormal_label": abnormal,
        "true_positive": tp,
        "false_positive": fp,
        "true_negative": tn,
        "false_negative": fn,
        "uncertain": uncertain,
        "precision_abnormal": round(tp / (tp + fp), 4) if tp + fp else None,
        "recall_abnormal": round(tp / (tp + fn), 4) if tp + fn else None,
        "confusion": [
            {"expected": expected, "predicted": predicted, "count": count}
            for (expected, predicted), count in sorted(confusion.items())
        ],
    }


def save_metrics(metrics: dict, path: str | Path) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return output
