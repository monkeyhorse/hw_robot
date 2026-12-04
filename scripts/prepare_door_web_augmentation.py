"""Prepare a training-only web augmentation arm alongside an existing mixed door dataset."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from augment_door_captures import backlight, decode, encode, foreground_occlusion, perspective


RECIPES = ('backlight', 'perspective', 'foreground_occlusion')
NAMES = ('door_open', 'door_closed')


def project_boxes(labels, matrix, width, height):
    projected = []
    for category, cx, cy, w, h in labels:
        left, right = (cx - w / 2) * width, (cx + w / 2) * width
        top, bottom = (cy - h / 2) * height, (cy + h / 2) * height
        corners = np.float64([[[left, top], [right, top], [right, bottom], [left, bottom]]])
        transformed = cv2.perspectiveTransform(corners, np.asarray(matrix))[0]
        if not np.isfinite(transformed).all():
            return None
        lower, upper = transformed.min(axis=0), transformed.max(axis=0)
        raw_size = upper - lower
        lo, hi = np.clip(lower, 0, [width, height]), np.clip(upper, 0, [width, height])
        size = hi - lo
        if np.any(size <= 0) or (size / raw_size).prod() < .98:
            return None
        center = (lo + hi) / 2
        projected.append((category, center[0] / width, center[1] / height, size[0] / width, size[1] / height))
    return projected


def occlusion_overlap(polygon, labels):
    """Keep the central door evidence clear and cover only a small part of the box edge."""
    polygon = np.float32(polygon)
    overlaps = []
    for _, cx, cy, w, h in labels:
        def overlap(half_width, half_height):
            frame = np.float32([
                [cx - half_width, cy - half_height], [cx + half_width, cy - half_height],
                [cx + half_width, cy + half_height], [cx - half_width, cy + half_height],
            ])
            return cv2.intersectConvexConvex(polygon, frame)[0]

        fraction = max(0., overlap(w / 2, h / 2)) / (w * h)
        if fraction > .075 or overlap(.38 * w, .4 * h) > 1e-7:
            return None
        overlaps.append(fraction)
    return overlaps if max(overlaps) >= .005 else None


def make_variant(recipe, image, labels, seed):
    rng = np.random.default_rng(seed)
    if recipe == 'backlight':
        changed, params = backlight(image, rng)
        return cv2.addWeighted(changed, .8, image, .2, 0), labels, params
    if recipe == 'perspective':
        changed, params = perspective(image, rng)
        height, width = image.shape[:2]
        boxes = project_boxes(labels, params['homography_source_to_output'], width, height)
        return (changed, boxes, params) if boxes is not None else None
    for _ in range(8):
        changed, params = foreground_occlusion(image, rng, width_scale=.55)
        fractions = occlusion_overlap(params['polygon_xy'], labels)
        if fractions is not None:
            return changed, labels, {**params, 'door_box_covered_fractions': fractions}
    return None


def copy_manifest_files(rows, source, destination):
    for row in rows:
        for kind in ('image', 'label'):
            if not row.get(kind):
                continue
            target = destination / row[kind]
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / row[kind], target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != row[f'{kind}_sha256']:
                raise ValueError(f'Source checksum mismatch: {target}')


def write_manifest(path, rows):
    path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')


def prepare(source, destination, seed):
    if destination.exists():
        raise FileExistsError(destination)
    rows = [json.loads(line) for line in (source/'manifest.jsonl').read_text(encoding='utf-8').splitlines()]
    originals = [row for row in rows if row['split'] == 'train' and row['domain'] == 'web']
    if not originals or any('web_original_image' in row for row in originals):
        raise ValueError('The source must have original web training images')
    additions, receipts = [], []
    with TemporaryDirectory(prefix=f'{destination.name}.', dir=destination.parent) as temp:
        stage = Path(temp)/'dataset'
        copy_manifest_files(rows, source, stage)
        for name in ('web_source_license', 'robot_group_plan.json'):
            path = source/name
            if path.is_dir():
                shutil.copytree(path, stage/name)
            elif path.is_file():
                shutil.copy2(path, stage/name)
        for row in originals:
            image_path = Path(row['image'])
            image = decode((source/image_path).read_bytes(), image_path.name)
            original_label = (source/row['label']).read_bytes()
            labels = []
            for line in original_label.decode('utf-8').splitlines():
                category, *box = line.split()
                labels.append((int(category), *map(float, box)))
            if not labels or any(c not in (0, 1) or w <= 0 or h <= 0 for c, _, _, w, h in labels):
                raise ValueError(f'Invalid annotation: {row["label"]}')
            for recipe in RECIPES:
                seed_key = f"{seed}:{row['image_sha256']}:{recipe}"
                variant_seed = int.from_bytes(hashlib.sha256(seed_key.encode()).digest()[:8], 'little')
                sample = make_variant(recipe, image, labels, variant_seed)
                receipt = {'review_id': row['review_id'], 'web_original_image': row['image'],
                           'recipe': recipe, 'accepted': sample is not None}
                receipts.append(receipt)
                if sample is None:
                    continue
                transformed, boxes, params = sample
                path = image_path.with_name(f'{image_path.stem}__{recipe}.jpg')
                label = Path(row['label']).with_name(f'{path.stem}.txt')
                image_bytes = encode(transformed)
                label_bytes = original_label if boxes is labels else (
                    ''.join(str(c) + ' ' + ' '.join(format(t, '.10f') for t in coords) + '\n'
                            for c, *coords in boxes).encode('utf-8')
                )
                with (stage/path).open('xb') as fp:
                    fp.write(image_bytes)
                with (stage/label).open('xb') as fp:
                    fp.write(label_bytes)
                additions.append({
                    **row, 'web_original_image': row['image'], 'image': path.as_posix(), 'label': label.as_posix(),
                    'image_sha256': hashlib.sha256(image_bytes).hexdigest(),
                    'label_sha256': hashlib.sha256(label_bytes).hexdigest(), 'recipe': recipe,
                    'parameters': params, 'seed': variant_seed,
                    'boxes': dict(Counter(NAMES[box[0]] for box in boxes)),
                })
                receipt.update(image=path.as_posix(), parameters=params)
        write_manifest(stage/'manifest.jsonl', rows + additions)
        write_manifest(stage/'augmentation_review.jsonl', receipts)
        (stage/'data.yaml').write_text(
            f'path: "{destination.as_posix()}"\ntrain: train/images\nval: val/images\n'
            'names:\n  0: door_open\n  1: door_closed\n', encoding='utf-8',
        )
        summary = {'source': source.as_posix(), 'seed': seed, 'web_originals': len(originals),
                   'accepted_variants': dict(Counter(row['recipe'] for row in additions)),
                   'rejected_variants': dict(Counter(row['recipe'] for row in receipts if not row['accepted']))}
        (stage/'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
        stage.rename(destination)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    print(json.dumps(prepare(args.source.resolve(), args.destination.resolve(), args.seed), indent=2))


if __name__ == '__main__':
    main()
