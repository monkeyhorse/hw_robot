"""Batch-convert phone photos to the project's 1280x960 Astra-style JPEGs."""

from __future__ import annotations

import argparse
from io import BytesIO
import json
import math
from pathlib import Path

from PIL import Image, ImageCms, ImageFilter, ImageOps


SIZE = (1280, 960)
HEIF_SUFFIXES = {'.heic', '.heics', '.heif', '.heifs', '.hif'}
IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'} | HEIF_SUFFIXES
# Neutral midtones measured from project captures. The blur is a mild visual approximation.
RGB_GAINS = (.985, .997, 1.011)
SOFTEN_RADIUS = .45
JPEG_QUALITY = 95
PAD_COLOR = (114, 114, 114)


def read_rgb(path: Path) -> tuple[Image.Image, dict]:
    with Image.open(path) as photo:
        orientation = photo.getexif().get(274, 1)
        upright = ImageOps.exif_transpose(photo)
        metadata = {
            'source_size': list(photo.size),
            'exif_orientation': orientation,
            'upright_size': list(upright.size),
            'source_color': 'assumed_srgb',
        }
        icc = upright.info.get('icc_profile')
        if icc:
            try:
                color = upright if upright.mode in {'RGB', 'CMYK', 'LAB', 'L'} else upright.convert('RGB')
                rgb = ImageCms.profileToProfile(
                    color, ImageCms.ImageCmsProfile(BytesIO(icc)), ImageCms.createProfile('sRGB'),
                    outputMode='RGB',
                )
                metadata['source_color'] = 'embedded_icc_converted_to_srgb'
                return rgb, metadata
            except ImageCms.PyCMSError:
                metadata['source_color'] = 'unsupported_icc_fallback'
        return upright.convert('RGB'), metadata


def astra_look(rgb: Image.Image, strength: float) -> Image.Image:
    if strength == 0:
        return rgb
    table = []
    for target_gain in RGB_GAINS:
        gain = 1 + (target_gain - 1) * strength
        table.extend(min(255, round(value * gain)) for value in range(256))
    return rgb.point(table).filter(ImageFilter.GaussianBlur(SOFTEN_RADIUS * strength))


def frame_photo(rgb: Image.Image, framing: str, strength: float) -> tuple[Image.Image, dict]:
    width, height = rgb.size
    out_w, out_h = SIZE
    if framing == 'auto':
        framing = 'fit' if height > width else 'crop'
    if framing == 'crop':
        ratio = out_w / out_h
        crop_w, crop_h = min(width, height * ratio), min(height, width / ratio)
        left, top = (width - crop_w) / 2, (height - crop_h) / 2
        crop = (left, top, left + crop_w, top + crop_h)
        frame = rgb.resize(SIZE, Image.Resampling.LANCZOS, box=crop)
        return astra_look(frame, strength), {
            'framing': framing, 'upright_crop_xyxy': crop, 'content_xyxy': (0, 0, out_w, out_h),
        }

    scale = min(out_w / width, out_h / height)
    scaled = (max(1, round(width * scale)), max(1, round(height * scale)))
    left, top = (out_w - scaled[0]) // 2, (out_h - scaled[1]) // 2
    frame = Image.new('RGB', SIZE, PAD_COLOR)
    frame.paste(astra_look(rgb.resize(scaled, Image.Resampling.LANCZOS), strength), (left, top))
    return frame, {
        'framing': framing, 'upright_crop_xyxy': (0, 0, width, height),
        'content_xyxy': (left, top, left + scaled[0], top + scaled[1]),
    }


def output_paths(files: list[Path], source: Path) -> list[Path]:
    relative = [file.relative_to(source) for file in files]
    occupied = {parent.as_posix().casefold() for path in relative for parent in path.parents}
    mapped = []
    for original in relative:
        result = original.with_suffix('.jpg')
        suffix = original.suffix[1:].lower()
        duplicate = 0
        while result.as_posix().casefold() in occupied:
            duplicate += 1
            result = original.with_name(f'{original.stem}__{suffix}_{duplicate}.jpg')
        occupied.add(result.as_posix().casefold())
        mapped.append(Path('images') / result)
    return mapped


def convert_folder(source: Path, output: Path, framing: str, strength: float) -> dict:
    files = sorted(
        (file for file in source.rglob('*') if file.is_file() and file.suffix.lower() in IMAGE_SUFFIXES),
        key=lambda file: (file.as_posix().casefold(), file.as_posix()),
    )
    if not files:
        raise ValueError(f'No supported photos in {source}')
    heif_supported = True
    if any(file.suffix.lower() in HEIF_SUFFIXES for file in files):
        try:
            from pillow_heif import register_heif_opener
        except ImportError:
            heif_supported = False
        else:
            register_heif_opener()

    output.mkdir(parents=True, exist_ok=True)
    completed = 0
    with (output / 'manifest.jsonl').open('x', encoding='utf-8', newline='\n') as manifest:
        for file, relative in zip(files, output_paths(files, source), strict=True):
            row = {'source': file.relative_to(source).as_posix(), 'output': relative.as_posix()}
            destination = output / relative
            temporary = destination.with_suffix('.jpg.part')
            try:
                if not heif_supported and file.suffix.lower() in HEIF_SUFFIXES:
                    raise ValueError('HEIC/HEIF requires pillow-heif (python -m pip install pillow-heif)')
                rgb, metadata = read_rgb(file)
                image, geometry = frame_photo(rgb, framing, strength)
                destination.parent.mkdir(parents=True, exist_ok=True)
                image.save(temporary, format='JPEG', quality=JPEG_QUALITY, subsampling=2)
                temporary.replace(destination)
                row.update(metadata, **geometry, status='converted')
                completed += 1
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                temporary.unlink(missing_ok=True)
                row.update(status='failed', error=str(error))
            manifest.write(json.dumps(row, ensure_ascii=False) + '\n')

    summary = {
        'source': str(source), 'output_size': SIZE, 'images': len(files), 'converted': completed,
        'failed': len(files) - completed, 'framing': framing, 'look_strength': strength,
        'rgb_gains_at_full_strength': RGB_GAINS, 'soften_radius_at_full_strength': SOFTEN_RADIUS,
        'jpeg_quality': JPEG_QUALITY, 'jpeg_chroma_subsampling': '4:2:0', 'manifest': 'manifest.jsonl',
    }
    (output / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path, help='Folder containing phone photos, including subfolders')
    parser.add_argument('output', type=Path, help='New or empty output folder')
    parser.add_argument('--framing', choices=('auto', 'crop', 'fit'), default='auto',
                        help='Auto crops landscape photos and fits portrait photos without clipping')
    parser.add_argument('--strength', type=float, default=1.,
                        help='Astra look from 0 to 1, with 0 applying framing only')
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if not source.is_dir():
        parser.error(f'Source folder does not exist: {source}')
    if source == output or (output.exists() and (not output.is_dir() or any(output.iterdir()))):
        parser.error('Choose a separate new or empty output folder')
    if not math.isfinite(args.strength) or not 0 <= args.strength <= 1:
        parser.error('Use an Astra look strength from 0 to 1')
    try:
        summary = convert_folder(source, output, args.framing, args.strength)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return int(summary['failed'] > 0)


if __name__ == '__main__':
    raise SystemExit(main())
