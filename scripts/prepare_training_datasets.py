"""Build traceable YOLO Detect copies from conservative source/scene group plans."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import shutil
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASETS = {
    'window_status_2class': ['window_closed', 'window_open'],
    'door_status_2class': ['door_closed', 'door_open'],
    'home_fire_indoor': ['fire', 'smoke'],
}


def orient_point(x: float, y: float, orientation: int) -> tuple[float, float]:
    transforms = {
        1: (x, y), 2: (1-x, y), 3: (1-x, 1-y), 4: (x, 1-y),
        5: (y, x), 6: (1-y, x), 7: (1-y, 1-x), 8: (y, 1-x),
    }
    if orientation not in transforms:
        raise ValueError('Unsupported EXIF orientation')
    return transforms[orientation]


def normalize_row(line: str, orientation: int = 1) -> tuple[str, bool, bool]:
    """Normalize each row independently, including files mixing boxes and polygons."""
    fields = line.split()
    cls = int(fields[0])
    values = [float(v) for v in fields[1:]]
    if cls not in (0, 1) or not all(math.isfinite(v) and 0 <= v <= 1 for v in values):
        raise ValueError('Invalid class/coordinates')
    polygon = len(values) != 4
    if not polygon:
        x, y, w, h = values
        if w <= 0 or h <= 0:
            raise ValueError('Nonpositive bounding box')
        points = [(x-w/2, y-h/2), (x+w/2, y-h/2), (x+w/2, y+h/2), (x-w/2, y+h/2)]
    elif len(values) >= 6 and len(values) % 2 == 0:
        points = list(zip(values[::2], values[1::2]))
    else:
        raise ValueError('Invalid YOLO row length')
    transformed = [orient_point(x, y, orientation) for x, y in points]
    xs, ys = zip(*transformed)
    bounds = [min(xs), min(ys), max(xs), max(ys)]
    clipped = any(v < 0 or v > 1 for v in bounds)
    x1, y1, x2, y2 = [max(0., min(1., v)) for v in bounds]
    if x2 <= x1 or y2 <= y1:
        raise ValueError('Degenerate box')
    return f'{cls} {(x1+x2)/2:.10f} {(y1+y2)/2:.10f} {x2-x1:.10f} {y2-y1:.10f}', polygon, clipped


def assign_splits(rows: list[dict], seed: int = 42) -> dict[str, str]:
    """Keep each source/scene component indivisible; fit size and class targets."""
    groups = defaultdict(list)
    for row in rows:
        groups[row['group_id']].append(row)
    if len(groups) < 3:
        raise ValueError('Fewer than three independent candidate groups')
    fractions = {'train': .7, 'val': .15, 'test': .15}
    total = len(rows)
    best = None
    rng = random.Random(seed)
    for _ in range(200):
        keys = list(groups)
        rng.shuffle(keys)
        keys.sort(key=lambda k: -len(groups[k]))
        counts = Counter()
        result = {}
        for key in keys:
            size = len(groups[key])
            # Absolute squared count error; giant groups remain intact.
            split = min(fractions, key=lambda s: sum((counts[t]+(size if t == s else 0)-total*fractions[t])**2 for t in fractions))
            result[key] = split
            counts[split] += size
        if all(counts[s] for s in fractions):
            score = sum((counts[s]/total-fractions[s])**2 for s in fractions)
            if best is None or score < best[0]:
                best = (score, result)
    if best is None:
        raise ValueError('Cannot create three nonempty grouped splits')
    return best[1]


def build(plans: Path, output: Path) -> None:
    from PIL import Image, ImageOps

    output = output.resolve()
    if output.exists():
        raise ValueError('Destination exists; refusing overwrite')
    if not output.is_relative_to(ROOT):
        raise ValueError('Destination must remain inside project')
    prepared = {}
    for dataset in DATASETS:
        plan = json.loads((plans / f'{dataset}_groups.json').read_text())
        for row in plan['rows']:
            for key, digest in [('source', 'sha256'), ('label', 'label_sha256')]:
                path = (ROOT / row[key]).resolve()
                if not path.is_relative_to(ROOT / 'data/public') or hashlib.sha256(path.read_bytes()).hexdigest() != row[digest]:
                    raise ValueError(f'Source changed since grouping audit: {path}')
        quarantined = set(plan.get('quarantine_groups', []))
        assignments = assign_splits([r for r in plan['rows'] if r['group_id'] not in quarantined])
        assignments.update({g: 'quarantine' for g in quarantined})
        # Optional manual scene merges are already reflected in group_id.
        prepared[dataset] = plan, assignments
    output.mkdir(parents=True)
    summaries = {}
    for dataset, (plan, assignments) in prepared.items():
        dest = output / dataset
        for split in ['train', 'val', 'test', 'quarantine']:
            for kind in ['images', 'labels']:
                (dest / split / kind).mkdir(parents=True)
        records = []
        totals = Counter()
        for row in plan['rows']:
            src = ROOT / row['source']
            split = assignments[row['group_id']]
            orientation = row['orientation']
            # Lossless PNG for transformed pixels; untouched images copied byte-for-byte.
            name = row['source_split'] + '__' + src.stem
            image = dest / split / 'images' / (name + ('.png' if orientation != 1 else src.suffix.lower()))
            label = dest / split / 'labels' / (name + '.txt')
            normalized = []
            for line in (ROOT / row['label']).read_text(encoding='utf-8-sig').splitlines():
                if line.strip():
                    box, polygon, clipped = normalize_row(line, orientation)
                    normalized.append(box)
                    totals['polygon_rows_converted'] += polygon
                    totals['boxes_clipped_to_image'] += clipped
            if orientation != 1:
                with Image.open(src) as raw:
                    ImageOps.exif_transpose(raw).convert('RGB').save(image, 'PNG')
                totals['exif_images_normalized'] += 1
            else:
                shutil.copy2(src, image)
            label.write_text('\n'.join(normalized) + ('\n' if normalized else ''), encoding='utf-8')
            with Image.open(image) as im:
                im.load()
                if im.getexif().get(274, 1) != 1:
                    raise ValueError('Output retains nontrivial EXIF')
            record = {**row, 'split': split, 'output_image': str(image.relative_to(dest)),
                      'output_label': str(label.relative_to(dest)),
                      'output_image_sha256': hashlib.sha256(image.read_bytes()).hexdigest(),
                      'output_label_sha256': hashlib.sha256(label.read_bytes()).hexdigest()}
            records.append(record)
        # Explicit, reproducible checks against the edge relations used for grouping.
        for i, j, reason in plan['edges']:
            if records[i]['split'] != records[j]['split']:
                raise ValueError(f'Grouping constraint violated: {reason}')
        sizes = Counter(r['split'] for r in records)
        groups = {s: len({r['group_id'] for r in records if r['split'] == s}) for s in ['train', 'val', 'test']}
        for s in sizes:
            if {p.stem for p in (dest / s / 'images').iterdir()} != {p.stem for p in (dest / s / 'labels').iterdir()}:
                raise ValueError('Image/label mismatch')
        summary = dict(images=len(records), splits=dict(sizes), groups=groups, changes=dict(totals),
                       cross_split_group_edges=0, seed=42, requested_ratio=[.7,.15,.15],
                       semantic_relabeling='not completed; original classes retained',
                       scope='Normalized grouped development data; inferred groups do not prove all source/video leakage has been eliminated.')
        (dest / 'data.yaml').write_text('path: '+json.dumps(dest.as_posix())+'\ntrain: train/images\nval: val/images\ntest: test/images\nnc: 2\nnames: '+json.dumps(DATASETS[dataset])+'\n', encoding='utf-8')
        (dest / 'manifest.json').write_text(json.dumps(dict(summary=summary,records=records),ensure_ascii=False,indent=2),encoding='utf-8')
        (dest / 'group_plan.json').write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf-8')
        summaries[dataset] = summary
        print(dataset, json.dumps(summary), flush=True)
    (output / 'summary.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--plans', type=Path, default=ROOT/'work/training_normalization_20261117')
    parser.add_argument('--output', type=Path, default=ROOT/'data/curated/training_v1_20261117')
    args = parser.parse_args()
    build(args.plans, args.output)
