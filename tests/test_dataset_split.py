import json
import tempfile
import unittest
from pathlib import Path

from scripts.split_dataset import split_manifest


class DatasetSplitTests(unittest.TestCase):
    def test_capture_sessions_never_overlap(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            entries = []
            for session in range(12):
                for frame in range(2):
                    entries.append({
                        "image": f"session_{session}/frame_{frame}.png",
                        "label": "closed" if session % 2 == 0 else "open",
                        "session": f"capture_{session}",
                        "target": "window",
                    })
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"entries": entries}), encoding="utf-8")
            summary = split_manifest(manifest, root / "split", seed=42)
            self.assertEqual(sum(summary["counts"].values()), 24)
            self.assertEqual(summary["session_overlap"], [])
            sessions = [set(summary["sessions"][name]) for name in ("train", "val", "test")]
            self.assertFalse(sessions[0] & sessions[1])
            self.assertFalse(sessions[0] & sessions[2])
            self.assertFalse(sessions[1] & sessions[2])


if __name__ == "__main__":
    unittest.main()
