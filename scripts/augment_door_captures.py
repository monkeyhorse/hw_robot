"""Generate reproducible image-only augmentations from local door captures."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np


IMAGE_SUFFIXES = {'.jpg', '.jpeg', '.png'}


def as_image(pixels):
    return np.rint(np.clip(pixels, 0., 255.)).astype(np.uint8)


def flip(image, rng):
    width = image.shape[1]
    return cv2.flip(image, 1), {'homography_source_to_output': [[-1, 0, width - 1], [0, 1, 0], [0, 0, 1]]}


def perspective(image, rng):
    height, width = image.shape[:2]
    corners = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    # Perturb an enlarged quadrilateral so the output has no extrapolated borders.
    outset = (corners - corners.mean(axis=0)) * .055
    offsets = rng.uniform(-.018, .018, (4, 2)) * [width, height]
    target = np.float32(corners + outset + offsets)
    matrix = cv2.getPerspectiveTransform(corners, target)
    warped = cv2.warpPerspective(image, matrix, (width, height), borderMode=cv2.BORDER_REPLICATE)
    return warped, {'homography_source_to_output': matrix.tolist()}


def exposure_color(image, rng):
    exposure = float(rng.uniform(.83, 1.17))
    saturation = float(rng.uniform(.84, 1.14))
    gains = rng.uniform(.91, 1.1, 3)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)[..., None].astype(np.float32)
    color = gray + (image.astype(np.float32) - gray) * saturation
    return as_image(color * exposure * np.float32(gains)), {
        'exposure_scale': exposure, 'saturation': saturation, 'bgr_gains': gains.tolist(),
    }


def motion_blur(image, rng):
    length = int(rng.integers(4, 9)) * 2 + 1
    if image.shape[1] < 1000:
        length = max(5, length - 4)
    angle = float(rng.uniform(-35, 35))
    axis = np.deg2rad(angle)
    middle = length // 2
    dx = int(round(middle * np.cos(axis)))
    dy = int(round(middle * np.sin(axis)))
    kernel = np.zeros((length, length), np.float32)
    cv2.line(kernel, (middle - dx, middle - dy), (middle + dx, middle + dy), 1., 1)
    kernel /= kernel.sum()
    return cv2.filter2D(image, -1, kernel), {'kernel_px': length, 'angle_degrees': angle}


def dim_noise(image, rng):
    expo = float(rng.uniform(.52, .72))
    noise = float(rng.uniform(2.2, 4.4))
    dark = image.astype(np.float32) * expo
    shared_noise = rng.standard_normal((*image.shape[:2], 1), dtype=np.float32) * noise
    color_noise = rng.standard_normal(image.shape, dtype=np.float32) * (noise * .28)
    return as_image(dark + shared_noise + color_noise), {'exposure_scale': expo, 'noise_sigma': noise}


def grid(image):
    height, width = image.shape[:2]
    return np.linspace(0, 1, width, dtype=np.float32)[None, :], np.linspace(0, 1, height, dtype=np.float32)[:, None]


def mix_light(image, alpha, bgr):
    return as_image(image.astype(np.float32) * (1. - alpha[..., None]) + np.float32(bgr) * alpha[..., None])


def backlight(image, rng):
    x, y = grid(image)
    origin = float(rng.uniform(.1, .27))
    from_left = bool(rng.integers(0, 2))
    horizontal = x if from_left else 1. - x
    soft_glow = np.exp(-((horizontal - origin) / .32) ** 2 - ((y - .28) / .57) ** 2)
    shadow = float(rng.uniform(.16, .30))
    glow = float(rng.uniform(.12, .24))
    dimmed = as_image(image * (1. - shadow * (1. - soft_glow[..., None])))
    result = mix_light(dimmed, soft_glow * glow, (252, 252, 255))
    return result, {'side': 'left' if from_left else 'right', 'glow_alpha': glow, 'shadow': shadow}


def glass_reflection(image, rng):
    x, y = grid(image)
    origin_x = float(rng.uniform(.28, .72))
    origin_y = float(rng.uniform(.19, .51))
    angle = float(rng.uniform(-28, -12))
    radians = np.deg2rad(angle)
    along = (x - origin_x) * np.cos(radians) + (y - origin_y) * np.sin(radians)
    across = -(x - origin_x) * np.sin(radians) + (y - origin_y) * np.cos(radians)
    length = float(rng.uniform(.14, .30))
    strength = float(rng.uniform(.29, .52))
    falloff = np.exp(-np.power(along / length, 4))
    bands = np.exp(-np.square(across / .006))
    bands += .58 * np.exp(-np.square((across - .029) / .008))
    bands += .21 * np.exp(-np.square(across / .035))
    mask = np.clip(falloff * bands * strength, 0., .6)
    return mix_light(image, mask, (255, 251, 239)), {
        'center_xy': [origin_x, origin_y], 'angle_degrees': angle, 'peak_alpha': float(mask.max()),
    }


def glare_bloom(image, rng, *, strength=1.):
    x, y = grid(image)
    center_x = float(rng.uniform(.31, .69))
    center_y = float(rng.uniform(.26, .64))
    radius_x = float(rng.uniform(.10, .20))
    radius_y = float(rng.uniform(.15, .28))
    alpha = strength * float(rng.uniform(.32, .5))
    ellipse = ((x - center_x) / radius_x) ** 2 + ((y - center_y) / radius_y) ** 2
    mask = alpha * (.8 * np.exp(-1.6 * ellipse) + .2 * np.exp(-.42 * ellipse))
    return mix_light(image, mask, (239, 251, 255)), {
        'center_xy': [center_x, center_y], 'radii_xy': [radius_x, radius_y], 'peak_alpha': alpha,
    }


def foreground_occlusion(image, rng, *, width_scale=1.):
    height, width = image.shape[:2]
    enters_from_left = bool(rng.integers(0, 2))
    reach = float(rng.uniform(.16, .27)) * width_scale
    start = float(rng.uniform(.19, .43))
    axis_x, axis_y = grid(image)
    polygon = np.float32([
        [0, start], [reach * .38, start + .025], [reach * .76, start + .10],
        [reach * .95, start + .23], [reach, .91], [reach * .89, 1.], [0, 1.],
    ])
    if not enters_from_left:
        polygon[:, 0] = 1 - polygon[:, 0]
    mask = np.zeros((height, width), np.float32)
    cv2.fillConvexPoly(mask, np.rint(polygon * np.float32([width - 1, height - 1])).astype(np.int32), 1.)
    coverage = float(np.mean(mask >= .5))
    feather = max(2., width * .006)
    alpha = .96 * cv2.GaussianBlur(mask, (0, 0), feather)
    side_x = axis_x if enters_from_left else 1. - axis_x
    shade = np.clip(1.15 - .72 * np.abs(side_x / reach - .44) - .28 * axis_y, .45, 1.15)
    palette = (np.array([35, 46, 49]), np.array([51, 53, 64]), np.array([69, 69, 64]))
    fabric = shade[..., None] * np.float32(palette[int(rng.integers(0, len(palette)))])
    fabric += rng.standard_normal((height, width, 1), dtype=np.float32) * 1.6
    blended = image.astype(np.float32) * (1. - alpha[..., None]) + fabric * alpha[..., None]
    return as_image(blended), {
        'side': 'left' if enters_from_left else 'right',
        'covered_fraction': coverage, 'polygon_xy': polygon.tolist(),
    }


def glare_with_occlusion(image, rng):
    reflected, glare = glare_bloom(image, rng, strength=.76)
    altered, foreground = foreground_occlusion(reflected, rng, width_scale=.8)
    return altered, {'glare': glare, 'foreground': foreground}


RECIPES = {
    'flip': flip, 'perspective': perspective, 'exposure_color': exposure_color, 'motion_blur': motion_blur,
    'dim_noise': dim_noise, 'backlight': backlight, 'glass_reflection': glass_reflection,
    'glare_bloom': glare_bloom, 'foreground_occlusion': foreground_occlusion, 'glare_occlusion': glare_with_occlusion,
}


def decode(data, name):
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f'Unable to decode {name}')
    return image


def encode(image, quality=94):
    ok, data = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError('JPEG encoding failed')
    return data.tobytes()


def thumbnail(image, label):
    tile = np.full((172, 196, 3), 33, np.uint8)
    h, w = image.shape[:2]
    scale = min(188 / w, 141 / h)
    preview = cv2.resize(image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    x = (tile.shape[1] - preview.shape[1]) // 2
    tile[4:4 + preview.shape[0], x:x + preview.shape[1]] = preview
    cv2.putText(tile, label, (8, 162), cv2.FONT_HERSHEY_SIMPLEX, .42, (240, 244, 245), 1, cv2.LINE_AA)
    return tile


def build_dataset(source, destination, seed, recipe_names=tuple(RECIPES)):
    recipes = {name: RECIPES[name] for name in recipe_names}
    if not recipes:
        raise ValueError('Choose at least one augmentation recipe')
    files = sorted(path for path in source.iterdir() if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES)
    if not files:
        raise ValueError(f'No source images in {source}')
    if len({p.stem.casefold() for p in files}) != len(files):
        raise ValueError('Input image names must have unique stems')
    images_dir = destination / 'images'
    images_dir.mkdir()
    sample_indices = {len(files) * n // 4 for n in range(4)}
    previews = []
    size_counts = Counter()
    inputs = []
    with (destination / 'manifest.jsonl').open('x', encoding='utf-8', newline='\n') as manifest:
        for index, path in enumerate(files):
            original = path.read_bytes()
            source_hash = hashlib.sha256(original).hexdigest()
            inputs.append((path, source_hash))
            image = decode(original, path.name)
            height, width = image.shape[:2]
            size_counts[f'{width}x{height}'] += 1
            samples = [thumbnail(image, path.stem + ' / original')] if index in sample_indices else None
            for key, recipe in recipes.items():
                variant_seed = int.from_bytes(hashlib.sha256(f'{seed}:{source_hash}:{key}'.encode()).digest()[:8], 'little')
                augmented, params = recipe(image, np.random.default_rng(variant_seed))
                if image.shape != augmented.shape or augmented.dtype != np.uint8:
                    raise ValueError(f'{key} produced unexpected image dimensions or type')
                output_name = f'{path.stem}__{key}.jpg'
                payload = encode(augmented)
                if decode(payload, output_name).shape != image.shape:
                    raise ValueError(f'{output_name} failed JPEG round-trip verification')
                (images_dir / output_name).write_bytes(payload)
                record = {'source_name': path.name, 'source_sha256': source_hash, 'output': f'images/{output_name}',
                          'output_sha256': hashlib.sha256(payload).hexdigest(), 'width': width, 'height': height,
                          'recipe': key, 'seed': variant_seed, 'parameters': params}
                manifest.write(json.dumps(record, ensure_ascii=False) + '\n')
                if samples is not None:
                    samples.append(thumbnail(augmented, key))
            if samples is not None:
                previews.append(np.hstack(samples))
    for path, source_hash in inputs:
        if hashlib.sha256(path.read_bytes()).hexdigest() != source_hash:
            raise RuntimeError(f'Source image changed during generation: {path.name}')
    (destination / 'preview.jpg').write_bytes(encode(np.vstack(previews), quality=90))
    return {'source_directory': str(source), 'source_count': len(files), 'source_sizes': dict(size_counts),
            'variants_per_source': len(recipes), 'generated_count': len(files) * len(recipes),
            'recipes': list(recipes), 'seed': seed, 'labels_generated': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--seed', type=int, default=20261126)
    parser.add_argument('--recipes', nargs='+', choices=tuple(RECIPES), default=tuple(RECIPES),
                        help='Generate only these recipes (default: all)')
    parser.add_argument('--merge-into', type=Path, help='Append the new batch to an existing category directory')
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if args.merge_into is not None and not args.merge_into.is_dir():
        parser.error('--merge-into must point to an existing category directory')
    cv2.setNumThreads(2)
    if output.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='.door_augmentation_', dir=output.parent) as temporary:
        staging = Path(temporary) / 'dataset'
        staging.mkdir()
        summary = build_dataset(source, staging, args.seed, args.recipes)
        (staging / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        staging.rename(output)
    result = {'output': str(output), **summary}
    if args.merge_into is not None:
        from merge_capture_augmentations import merge_batches
        result['merge'] = merge_batches(args.merge_into, [output])
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
