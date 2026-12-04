from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import defaultdict
from pathlib import Path


def split_manifest(input_path: Path, output_dir: Path, seed: int = 42) -> dict:
    raw = json.loads(input_path.read_text(encoding="utf-8"))
    entries = raw.get("entries", raw) if isinstance(raw, dict) else raw
    if not entries:
        raise ValueError("Manifest has no entries")
    groups: dict[tuple[str, str], dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    seen: set[str] = set()
    for entry in entries:
        for key in ("image", "label", "session", "target"):
            if not entry.get(key):
                raise ValueError(f"Entry missing {key}: {entry}")
        if entry["image"] in seen:
            raise ValueError(f"Duplicate image: {entry['image']}")
        seen.add(entry["image"])
        groups[(entry["target"], entry["label"])][entry["session"]].append(entry)

    splits = {"train": [], "val": [], "test": []}
    ratios = {"train": 0.70, "val": 0.15, "test": 0.15}
    for stratification, sessions in groups.items():
        names = sorted(sessions, key=lambda value: hashlib.sha256(f"{seed}:{value}".encode()).hexdigest())
        random.Random(seed).shuffle(names)
        total = sum(len(sessions[name]) for name in names)
        cumulative = 0
        for name in names:
            cumulative += len(sessions[name])
            fraction = cumulative / total
            split = "train" if fraction <= ratios["train"] else "val" if fraction <= ratios["train"] + ratios["val"] else "test"
            # A single final session should not force every small group into test.
            if len(names) == 1:
                split = "train"
            splits[split].extend(sessions[name])

    session_sets = {name: {entry["session"] for entry in items} for name, items in splits.items()}
    overlap = (session_sets["train"] & session_sets["val"]) | (session_sets["train"] & session_sets["test"]) | (session_sets["val"] & session_sets["test"])
    if overlap:
        raise AssertionError(f"Capture-session leakage: {sorted(overlap)}")
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, items in splits.items():
        (output_dir / f"{name}.json").write_text(json.dumps({"entries": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "seed": seed,
        "source": str(input_path),
        "counts": {name: len(items) for name, items in splits.items()},
        "sessions": {name: sorted(values) for name, values in session_sets.items()},
        "session_overlap": [],
        "note": "Grouped by target, label and capture session to reduce adjacent-frame leakage",
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Split real-image manifests by capture session, never by adjacent frames")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    summary = split_manifest(args.manifest, args.output_dir, args.seed)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
