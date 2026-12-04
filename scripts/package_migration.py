from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED_DIRS = {".git", ".venv", "__pycache__", ".idea", ".vscode"}
EXCLUDED_FILES = {"auth.json", ".env", "MIGRATION_MANIFEST.json"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".pem", ".key"}


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description="Package the project and handoff documents for another device")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or ROOT.parent / f"{ROOT.name}_migration_{datetime.now():%Y%m%d}.zip"
    if output.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("Write the migration ZIP outside the project directory")
    files = []
    skipped = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if any(part in EXCLUDED_DIRS for part in relative.parts):
            continue
        if path.name in EXCLUDED_FILES or path.suffix.lower() in EXCLUDED_SUFFIXES:
            if path.name != "MIGRATION_MANIFEST.json":
                skipped.append(str(relative))
            continue
        files.append((path, relative))
    manifest = {
        "project": ROOT.name,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "file_count": len(files),
        "files": [{"path": rel.as_posix(), "bytes": path.stat().st_size, "sha256": digest(path)} for path, rel in files],
        "excluded_sensitive_or_transient_files": skipped,
        "note": "Includes source, docs, research and run evidence; excludes credentials, VCS internals and caches",
    }
    manifest_path = ROOT / "MIGRATION_MANIFEST.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for path, relative in files:
            archive.write(path, (Path(ROOT.name) / relative).as_posix())
        archive.write(manifest_path, (Path(ROOT.name) / manifest_path.name).as_posix())
    with zipfile.ZipFile(output) as archive:
        bad = archive.testzip()
        if bad:
            raise RuntimeError(f"ZIP integrity check failed at {bad}")
    archive_hash = digest(output)
    hash_path = output.with_suffix(output.suffix + ".sha256")
    hash_path.write_text(f"{archive_hash} *{output.name}\n", encoding="ascii")
    print(json.dumps({
        "archive": str(output), "bytes": output.stat().st_size,
        "file_count_in_manifest": len(files), "zip_entries": len(files) + 1,
        "sha256": archive_hash, "hash_file": str(hash_path),
        "integrity": "passed", "skipped": skipped,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
