"""Append image augmentation batches to an existing category and keep their manifests."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import shutil
from tempfile import TemporaryDirectory

import numpy as np

from augment_door_captures import decode, encode, thumbnail


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def file_digest(path):
    return sha256(path.read_bytes()).hexdigest()


def load_batch(folder):
    summary = read_json(folder / 'summary.json')
    rows = [json.loads(line) for line in (folder / 'manifest.jsonl').read_text(encoding='utf-8').splitlines()]
    names = set()
    for row in rows:
        output = PurePosixPath(row['output'])
        if (len(output.parts) != 2 or output.parts[0] != 'images' or output.suffix.lower() != '.jpg'
                or '\\' in output.name or ':' in output.name):
            raise ValueError(f'Invalid image path in {folder}: {row["output"]}')
        name = output.name.casefold()
        if name in names:
            raise ValueError(f'Duplicate image path in {folder}: {row["output"]}')
        names.add(name)
        if file_digest(folder / output) != row['output_sha256']:
            raise ValueError(f'Image checksum mismatch: {folder / output}')
    files = {p.name.casefold() for p in (folder / 'images').iterdir() if p.is_file()}
    if names != files or summary['generated_count'] != len(rows):
        raise ValueError(f'Image files and manifest records disagree in {folder}')
    return summary, rows


def image_key(row):
    return row['source_sha256'], row['recipe'], row['output_sha256']


def available_name(row, names):
    output = PurePosixPath(row['output'])
    if output.name.casefold() not in names:
        return output
    suffix = f"{row['output_sha256'][:12]}_{row['source_sha256'][:12]}"
    candidate = output.with_name(f'{output.stem}__{suffix}.jpg')
    number = 2
    while candidate.name.casefold() in names:
        candidate = output.with_name(f'{output.stem}__{suffix}_{number}.jpg')
        number += 1
    return candidate


def build_preview(folder, groups, source_directory):
    source_groups = list(groups.values())
    columns = min(10, max(map(len, source_groups)))
    sample_indices = sorted({len(source_groups) * n // 4 for n in range(4)})
    preview_rows = []
    for index in sample_indices:
        group = source_groups[index]
        name = Path(group[0]['source_name']).name
        original = source_directory / name
        tiles = []
        if original.is_file() and file_digest(original) == group[0]['source_sha256']:
            tiles.append(thumbnail(decode(original.read_bytes(), name), name))
        else:
            tiles.append(thumbnail(np.full((120, 180, 3), 33, np.uint8), name))
        for row in group[:columns]:
            pixels = decode((folder / row['output']).read_bytes(), row['output'])
            tiles.append(thumbnail(pixels, row['recipe']))
        tiles.extend(np.full_like(tiles[0], 33) for _ in range(columns + 1 - len(tiles)))
        preview_rows.append(np.hstack(tiles))
    (folder / 'preview.jpg').write_bytes(encode(np.vstack(preview_rows), quality=90))


def refresh_collection_summary(parent):
    index = parent / 'summary.json'
    if not index.is_file():
        return
    previous = read_json(index)
    if 'raw_groups' not in previous:
        return
    counts = {}
    for group in previous['raw_groups']:
        category = parent / group / 'summary.json'
        if category.is_file():
            summary = read_json(category)
            counts[group] = {key: summary[key] for key in ('source_count', 'generated_count')}
    current = {**previous, 'current_augmented': counts,
               'current_augmented_total': sum(row['generated_count'] for row in counts.values())}
    if current != previous:
        with TemporaryDirectory(prefix='.merge_index_', dir=parent) as staging:
            update = Path(staging) / index.name
            write_json(update, current)
            update.replace(index)


def merge_batches(target, sources):
    target = target.resolve()
    sources = [source.resolve() for source in sources]
    if any(source == target or source.is_relative_to(target) or target.is_relative_to(source)
           for source in sources):
        raise ValueError('Target and incoming batches must be separate directories')

    lock = target.parent / '.merge_augmentation.lock'
    lock.mkdir()
    try:
        return merge_into_category(target, sources)
    finally:
        lock.rmdir()


def publish_with_open_directory(target, merged, backup, copies):
    # Windows can refuse to rename a directory that an image viewer has open.
    metadata = ('preview.jpg', 'summary.json', 'manifest.jsonl')
    backup.mkdir()
    for name in metadata:
        if (target / name).is_file():
            shutil.copy2(target / name, backup / name)
    appended = []
    replaced = []
    try:
        for _, output, _ in copies:
            destination = target / output
            with (merged / output).open('rb') as source, destination.open('xb') as handle:
                appended.append(destination)
                shutil.copyfileobj(source, handle)
        for name in metadata:
            (merged / name).replace(target / name)
            replaced.append(name)
        load_batch(target)
    except BaseException:
        for name in reversed(replaced):
            old = backup / name
            if old.is_file():
                old.replace(target / name)
            else:
                (target / name).unlink()
        for destination in reversed(appended):
            destination.unlink()
        raise


def merge_into_category(target, sources):
    summary, rows = load_batch(target)
    originals = {image_key(row) for row in rows}
    names = {PurePosixPath(row['output']).name.casefold() for row in rows}
    batches = list(summary.get('merged_batches', []))
    seeds = {seed for seed in summary.get('batch_seeds', [summary.get('seed')]) if seed is not None}
    copies = []
    skipped = 0
    for source in sources:
        incoming, candidates = load_batch(source)
        if incoming.get('labels_generated') or (source / 'labels').exists():
            raise ValueError(f'Use an image-only augmentation batch: {source}')
        added_before = len(copies)
        for row in candidates:
            key = image_key(row)
            if key in originals:
                skipped += 1
                continue
            output = available_name(row, names)
            copies.append((source / row['output'], output, row['output_sha256']))
            rows.append({**row, 'output': output.as_posix()})
            originals.add(key)
            names.add(output.name.casefold())
        added = len(copies) - added_before
        if added:
            batches.append({'directory': str(source), 'added': added})
            seeds.update(seed for seed in incoming.get('batch_seeds', [incoming.get('seed')]) if seed is not None)

    if copies:
        rows.sort(key=lambda row: (row['source_name'].casefold(), row['source_sha256'], row['output']))
        groups = defaultdict(list)
        for row in rows:
            groups[row['source_sha256']].append(row)
        sizes = Counter(f'{group[0]["width"]}x{group[0]["height"]}' for group in groups.values())
        variants = {len(group) for group in groups.values()}
        summary.update(
            source_count=len(groups), source_sizes=dict(sizes),
            variants_per_source=next(iter(variants)) if len(variants) == 1 else None,
            generated_count=len(rows), recipes=sorted({row['recipe'] for row in rows}),
            seed=next(iter(seeds)) if len(seeds) == 1 else None, batch_seeds=sorted(seeds),
            source_selection='combined image augmentation batches', merged_batches=batches,
        )

        with TemporaryDirectory(prefix='.merge_augmentation_', dir=target.parent) as temporary:
            staging = Path(temporary).resolve()
            if staging.parent != target.parent:
                raise RuntimeError(f'Unexpected staging directory: {staging}')
            merged = staging / 'merged'
            backup = staging / 'previous'
            shutil.copytree(target, merged)
            for original, output, digest in copies:
                destination = merged / output
                shutil.copy2(original, destination)
                if file_digest(destination) != digest:
                    raise ValueError(f'Incoming image changed during merge: {original}')
            with (merged / 'manifest.jsonl').open('w', encoding='utf-8', newline='\n') as manifest:
                for row in rows:
                    manifest.write(json.dumps(row, ensure_ascii=False) + '\n')
            write_json(merged / 'summary.json', summary)
            build_preview(merged, groups, Path(summary['source_directory']))
            load_batch(merged)
            try:
                target.rename(backup)
            except PermissionError as error:
                if os.name != 'nt' or getattr(error, 'winerror', None) not in (5, 32):
                    raise
                publish_with_open_directory(target, merged, backup, copies)
            else:
                try:
                    merged.rename(target)
                except BaseException:
                    backup.rename(target)
                    raise

    refresh_collection_summary(target.parent)
    return {'target': str(target), 'added': len(copies), 'duplicates_skipped': skipped,
            'source_count': summary['source_count'], 'generated_count': summary['generated_count']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path, help='Existing category directory')
    parser.add_argument('incoming', type=Path, nargs='+', help='Image augmentation batch directories')
    args = parser.parse_args()
    print(json.dumps(merge_batches(args.target, args.incoming), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
