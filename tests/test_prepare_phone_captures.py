import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

if importlib.util.find_spec('PIL'):
    from PIL import Image
    from scripts.prepare_phone_captures import convert_folder, frame_photo, read_rgb


@unittest.skipUnless(importlib.util.find_spec('PIL'), 'Phone capture conversion requires Pillow')
class PhoneCaptureTests(unittest.TestCase):
    def test_landscape_center_crop_preserves_aspect(self):
        raw = Image.new('RGB', (1600, 900), 'red')
        raw.paste('green', (200, 0, 1400, 900))
        image, geometry = frame_photo(raw, 'auto', 0)
        self.assertEqual(image.size, (1280, 960))
        self.assertEqual(geometry['upright_crop_xyxy'], (200, 0, 1400, 900))
        self.assertEqual(geometry['content_xyxy'], (0, 0, 1280, 960))
        self.assertEqual(image.getpixel((640, 480)), (0, 128, 0))

    def test_exif_rotation_applies_before_portrait_fit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rotated.jpg'
            raw = Image.new('RGB', (800, 600), 'blue')
            raw.paste('red', (0, 0, 400, 600))
            exif = raw.getexif()
            exif[274] = 6
            raw.save(path, exif=exif)
            upright, metadata = read_rgb(path)
            image, geometry = frame_photo(upright, 'auto', 0)
            self.assertEqual(metadata['exif_orientation'], 6)
            self.assertEqual(metadata['upright_size'], [600, 800])
            self.assertEqual(geometry['framing'], 'fit')
            self.assertEqual(geometry['content_xyxy'], (280, 0, 1000, 960))
            self.assertEqual(image.getpixel((0, 0)), (114, 114, 114))
            self.assertGreater(image.getpixel((640, 100))[0], 240)
            self.assertGreater(image.getpixel((640, 850))[2], 240)

    def test_batch_keeps_both_colliding_stems_and_reports_bad_image(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / 'phone', root / 'astra'
            (source / 'door01').mkdir(parents=True)
            for suffix in ('.jpg', '.png'):
                Image.new('RGB', (640, 480), 'gray').save(source / 'door01' / f'frame{suffix}')
            (source / 'broken.jpg').write_bytes(b'broken')
            originals = {path: path.read_bytes() for path in source.rglob('*') if path.is_file()}

            summary = convert_folder(source, output, 'auto', 1)

            self.assertEqual((summary['converted'], summary['failed']), (2, 1))
            rows = [json.loads(line) for line in (output / 'manifest.jsonl').read_text(encoding='utf-8').splitlines()]
            images = [output / row['output'] for row in rows if row['status'] == 'converted']
            self.assertEqual(len(set(images)), 2)
            self.assertTrue(all(img.parent.name == 'door01' for img in images))
            for image in images:
                with Image.open(image) as saved:
                    self.assertEqual((saved.format, saved.mode, saved.size), ('JPEG', 'RGB', (1280, 960)))
            self.assertEqual(originals, {path: path.read_bytes() for path in originals})
