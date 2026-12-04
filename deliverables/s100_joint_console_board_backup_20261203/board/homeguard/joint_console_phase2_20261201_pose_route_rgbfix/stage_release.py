
"""Prepare a sibling Phase 2 release without changing the source release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import tempfile


ROOT = Path(__file__).resolve().parent


def document(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def stage(base, target):
    base = base.resolve(strict=True)
    target = target.absolute()
    if target.parent.resolve() != base.parent or target.exists() or target.is_symlink():
        raise ValueError("新发行目录须位于原发行目录旁且尚未存在")

    mismatches = [name for name, expected in document(ROOT / "base_files.json").items()
                  if not (base / name).is_file() or digest(base / name) != expected]
    if mismatches:
        raise ValueError("板端基线与离线快照有差异，先重新合并：" + ", ".join(mismatches))

    entry = document(ROOT / "models.json")["fire_smoke"]
    model = ROOT / "models/fire_smoke.rknn"
    record = document(model.with_suffix(".rknn.json"))
    if (record["rknn_sha256"] != digest(model) or record["onnx_sha256"] != entry["onnx_sha256"]
            or record["platform"] != "rk3588" or entry["names"] != {"0": "fire", "1": "smoke"}):
        raise ValueError("烟火候选模型校验失败")

    with tempfile.TemporaryDirectory(prefix=".homeguard-stage-", dir=base.parent) as work:
        pending = Path(work) / "release"
        shutil.copytree(base, pending, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        if any((pending / name).is_symlink() for name in ("homeguard_phase1", "window_site_v8m_assets")):
            raise ValueError("基线软件或模型目录是符号链接，无法安全暂存")
        for path in (ROOT / "homeguard_phase1").glob("*.py"):
            destination = pending / "homeguard_phase1" / path.name
            destination.unlink(missing_ok=True)
            shutil.copy2(path, destination)
        assets = pending / "window_site_v8m_assets"
        catalog = assets / "models.json"
        existing = document(base / "window_site_v8m_assets/models.json")
        existing["fire_smoke"] = entry
        catalog.unlink()
        catalog.write_text(json.dumps(existing, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        models = assets / "models"
        if models.is_symlink():
            originals = (base / "window_site_v8m_assets/models").resolve(strict=True)
            models.unlink()
            models.mkdir()
            for original in originals.iterdir():
                (models / original.name).symlink_to(original)
        else:
            models.mkdir(exist_ok=True)
        for source in (model, model.with_suffix(".rknn.json")):
            destination = models / source.name
            destination.unlink(missing_ok=True)
            shutil.copy2(source, destination)
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        pending.rename(target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    print(stage(args.base, args.target))


if __name__ == "__main__":
    main()

