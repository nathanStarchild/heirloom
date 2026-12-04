"""Quarter-turn rotation of staged photos without losing image quality.

JPEGs are never re-encoded: only the EXIF orientation value changes, which
browsers and Google Drive apply when showing the photo. Other files are
rotated pixel by pixel, which is only lossless for lossless formats, so only
PNG is accepted.
"""

import io
import os
import struct
import tempfile
from pathlib import Path

from PIL import Image, PngImagePlugin

ORIENTATION_TAG = 0x0112
SHORT = 3
EXIF_HEADER = b"Exif\x00\x00"

# EXIF orientation after one more quarter turn clockwise. Values 2, 4, 5 and 7
# are the mirrored orientations.
CLOCKWISE = {1: 6, 6: 3, 3: 8, 8: 1, 2: 7, 7: 4, 4: 5, 5: 2}
ANTICLOCKWISE = {after: before for before, after in CLOCKWISE.items()}

# Markers without a length field.
_STANDALONE = {0x01, *range(0xD0, 0xD8)}


class RotationError(Exception):
    """The file cannot be rotated; the message is safe to show."""


def rotate_file(path, content_type, clockwise=True):
    """Rotate the image at path a quarter turn, replacing the file atomically."""
    path = Path(path)
    content_type = (content_type or "").lower()
    if content_type in ("image/jpeg", "image/jpg", "image/pjpeg"):
        data = _rotate_jpeg(path.read_bytes(), clockwise)
    elif content_type == "image/png":
        data = _rotate_png(path, clockwise)
    else:
        raise RotationError("Only JPEG and PNG photos can be rotated.")
    _replace(path, data)


def _replace(path, data):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, prefix=".tmp-", delete=False
    ) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        except BaseException:
            os.unlink(tmp.name)
            raise
    os.replace(tmp.name, path)


def _rotate_png(path, clockwise):
    try:
        with Image.open(path) as image:
            if image.format != "PNG":
                raise RotationError("The photo is not a valid PNG.")
            method = (
                Image.Transpose.ROTATE_270 if clockwise else Image.Transpose.ROTATE_90
            )
            rotated = image.transpose(method)
            buffer = io.BytesIO()
            rotated.save(buffer, format="PNG", pnginfo=_png_text(image))
    except (OSError, SyntaxError) as error:
        raise RotationError("The photo could not be read.") from error
    return buffer.getvalue()


def _png_text(image):
    info = PngImagePlugin.PngInfo()
    for key, value in getattr(image, "text", {}).items():
        info.add_text(key, value)
    return info


# JPEG: find or add the APP1 Exif segment and change only the orientation.


def _segments(data):
    """Yield (marker, start, end) for each header segment before the image data."""
    if data[:2] != b"\xff\xd8":
        raise RotationError("The photo is not a valid JPEG.")
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            raise RotationError("The photo is not a valid JPEG.")
        marker = data[pos + 1]
        if marker == 0xFF:
            pos += 1
            continue
        if marker in _STANDALONE:
            pos += 2
            continue
        (length,) = struct.unpack(">H", data[pos + 2 : pos + 4])
        end = pos + 2 + length
        if length < 2 or end > len(data):
            raise RotationError("The photo is not a valid JPEG.")
        yield marker, pos, end
        if marker == 0xDA:  # Start of scan: compressed data follows.
            return
        pos = end
    raise RotationError("The photo is not a valid JPEG.")


def _rotate_jpeg(data, clockwise):
    turn = CLOCKWISE if clockwise else ANTICLOCKWISE
    insert_at = 2
    for marker, start, end in _segments(data):
        if marker == 0xE1 and data[start + 4 : start + 10] == EXIF_HEADER:
            tiff = data[start + 10 : end]
            new_tiff = _set_orientation(tiff, turn)
            return data[:start] + _app1(new_tiff) + data[end:]
        if marker == 0xE0:
            # Keep a JFIF header first, where some readers expect it.
            insert_at = end
    tiff = _new_tiff(turn[1])
    return data[:insert_at] + _app1(tiff) + data[insert_at:]


def _app1(tiff):
    payload = EXIF_HEADER + tiff
    if len(payload) + 2 > 0xFFFF:
        raise RotationError("The photo's metadata is too large to update.")
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def _new_tiff(orientation):
    """A minimal little-endian TIFF block holding only an orientation."""
    return (
        b"II*\x00"
        + struct.pack("<I", 8)
        + struct.pack("<H", 1)
        + struct.pack("<HHIHH", ORIENTATION_TAG, SHORT, 1, orientation, 0)
        + struct.pack("<I", 0)
    )


def _set_orientation(tiff, turn):
    """Return the TIFF block with a new orientation, leaving all else in place."""
    if len(tiff) < 8 or tiff[:2] not in (b"II", b"MM"):
        raise RotationError("The photo's metadata could not be read.")
    order = "<" if tiff[:2] == b"II" else ">"
    (ifd0,) = struct.unpack(order + "I", tiff[4:8])
    if ifd0 + 2 > len(tiff):
        raise RotationError("The photo's metadata could not be read.")
    (count,) = struct.unpack(order + "H", tiff[ifd0 : ifd0 + 2])
    entries_end = ifd0 + 2 + 12 * count
    if entries_end + 4 > len(tiff):
        raise RotationError("The photo's metadata could not be read.")

    for index in range(count):
        entry = ifd0 + 2 + 12 * index
        tag, kind, number = struct.unpack(order + "HHI", tiff[entry : entry + 8])
        if tag == ORIENTATION_TAG:
            if kind != SHORT or number != 1:
                raise RotationError("The photo's orientation could not be read.")
            (current,) = struct.unpack(order + "H", tiff[entry + 8 : entry + 10])
            value = struct.pack(order + "H", turn.get(current, turn[1]))
            return tiff[: entry + 8] + value + tiff[entry + 10 :]

    # No orientation yet: append a copy of IFD0 with one more entry and point
    # the header at it. Existing offsets are from the TIFF start, so appending
    # leaves every other value where it was.
    entries = [tiff[ifd0 + 2 + 12 * i : ifd0 + 14 + 12 * i] for i in range(count)]
    entries.append(struct.pack(order + "HHIHH", ORIENTATION_TAG, SHORT, 1, turn[1], 0))
    entries.sort(key=lambda raw: struct.unpack(order + "H", raw[:2])[0])
    next_ifd = tiff[entries_end : entries_end + 4]
    padding = b"\x00" * (len(tiff) % 2)  # IFDs start on a word boundary.
    new_ifd = len(tiff) + len(padding)
    return (
        tiff[:4]
        + struct.pack(order + "I", new_ifd)
        + tiff[8:]
        + padding
        + struct.pack(order + "H", len(entries))
        + b"".join(entries)
        + next_ifd
    )
