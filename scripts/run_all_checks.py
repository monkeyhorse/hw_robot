from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description="Run all Windows-side acceptance checks and demos")
    parser.add_argument("--output", type=Path, default=ROOT / "runs/windows_acceptance")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    steps = [
        ("scene_validation", [sys.executable, "scripts/validate_scene.py"]),
        ("unit_tests", [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]),
        ("perception_evaluation", [sys.executable, "scripts/evaluate_perception.py"]),
        ("normal_demo", [sys.executable, "scripts/run_demo.py", "--scenario", "default", "--mission-id", f"accept-{stamp}-normal"]),
        ("active_review_demo", [sys.executable, "scripts/run_demo.py", "--scenario", "anomaly_review", "--mission-id", f"accept-{stamp}-anomaly"]),
        ("obstacle_recovery_demo", [sys.executable, "scripts/run_demo.py", "--scenario", "obstacle_recovery", "--mission-id", f"accept-{stamp}-obstacle"]),
    ]
    results = []
    for name, command in steps:
        print(f"\n=== {name} ===", flush=True)
        completed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, encoding="utf-8", errors="replace")
        log = args.output / f"{name}.log"
        log.write_text(completed.stdout + "\n" + completed.stderr, encoding="utf-8")
        print(completed.stdout[-2500:])
        if completed.returncode:
            print(completed.stderr[-2500:])
        results.append({"name": name, "command": command, "returncode": completed.returncode, "log": str(log)})
        if completed.returncode:
            break
    passed = all(item["returncode"] == 0 for item in results) and len(results) == len(steps)
    summary = {
        "timestamp": stamp,
        "status": "passed" if passed else "failed",
        "completed_steps": len(results),
        "total_steps": len(steps),
        "results": results,
        "demos": {
            "normal": str(ROOT / "runs" / f"accept-{stamp}-normal" / "report.html"),
            "active_review": str(ROOT / "runs" / f"accept-{stamp}-anomaly" / "report.html"),
            "obstacle_recovery": str(ROOT / "runs" / f"accept-{stamp}-obstacle" / "report.html"),
        },
        "perception_metrics": str(ROOT / "runs/evaluation/perception_metrics.json"),
    }
    summary_path = args.output / "summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nAcceptance: {summary['status']}\nSummary: {summary_path}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
