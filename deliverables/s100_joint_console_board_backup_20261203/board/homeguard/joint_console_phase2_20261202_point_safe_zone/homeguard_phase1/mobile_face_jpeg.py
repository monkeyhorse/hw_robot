"""Validate a bounded phone JPEG in memory before passing its pixels to OpenCV."""

import base64
import binascii
from hashlib import sha256
import re


MAX_JPEG_BYTES = 3 * 1024 * 1024 // 2
MAX_BASE64_CHARS = 4 * ((MAX_JPEG_BYTES + 2) // 3)
MAX_DIMENSION = 4096
MAX_PIXELS = 12_600_000
# Inside entropy-coded scan data, FF00 is a literal FF and FFD0..D7 restart the scan.
_NEXT_SCAN_MARKER = re.compile(rb"\xff(?![\x00\xff\xd0-\xd7])")


class InvalidPhoneImage(ValueError):
    pass


def _dimensions(data):
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise InvalidPhoneImage
    position = 2
    size = None
    saw_scan = False
    # A normal phone photo uses a few dozen segments, including progressive scans.
    for _ in range(512):
        if position >= len(data) or data[position] != 0xff:
            raise InvalidPhoneImage
        while position < len(data) and data[position] == 0xff:
            position += 1
        if position >= len(data):
            raise InvalidPhoneImage
        marker = data[position]
        position += 1
        if marker == 0xd9:
            if saw_scan and position == len(data):
                return size
            raise InvalidPhoneImage
        if position + 2 > len(data):
            raise InvalidPhoneImage
        length = int.from_bytes(data[position:position + 2], "big")
        end = position + length
        if length < 2 or end > len(data):
            raise InvalidPhoneImage
        if marker in (0xc0, 0xc1, 0xc2):
            if size is not None or length < 8 or data[position + 2] != 8:
                raise InvalidPhoneImage
            height = int.from_bytes(data[position + 3:position + 5], "big")
            width = int.from_bytes(data[position + 5:position + 7], "big")
            components = data[position + 7]
            if (components not in (1, 3) or length != 8 + 3 * components
                    or not 0 < width <= MAX_DIMENSION or not 0 < height <= MAX_DIMENSION
                    or width * height > MAX_PIXELS):
                raise InvalidPhoneImage
            size = (height, width)
        elif marker == 0xda:
            if size is None or length < 8 or length != 6 + 2 * data[position + 2]:
                raise InvalidPhoneImage
            next_marker = _NEXT_SCAN_MARKER.search(data, end)
            if next_marker is None:
                raise InvalidPhoneImage
            saw_scan = True
            position = next_marker.start()
            continue
        elif not (0xe0 <= marker <= 0xef or marker in (0xdb, 0xc4, 0xdd, 0xfe)):
            raise InvalidPhoneImage
        position = end
    raise InvalidPhoneImage


def decode_phone_jpeg(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= MAX_BASE64_CHARS:
        raise InvalidPhoneImage
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise InvalidPhoneImage from None
    if len(data) > MAX_JPEG_BYTES:
        raise InvalidPhoneImage
    height, width = _dimensions(data)

    import cv2
    import numpy as np

    try:
        # IMREAD_COLOR also applies a phone's EXIF orientation when present.
        pixels = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        raise InvalidPhoneImage from None
    if pixels is None or pixels.shape not in ((height, width, 3), (width, height, 3)):
        raise InvalidPhoneImage
    return sha256(data).digest(), pixels
