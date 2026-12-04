import io
import struct
import tempfile
from pathlib import Path

from django.test import SimpleTestCase
from PIL import Image, ImageChops, ImageOps

from .rotation import (
    ANTICLOCKWISE,
    CLOCKWISE,
    ORIENTATION_TAG,
    RotationError,
    rotate_file,
)


def sample_image():
    """A wide image with distinct corners, so every turn and mirror differs."""
    image = Image.new("RGB", (40, 20), "white")
    image.paste((255, 0, 0), (0, 0, 10, 10))
    image.paste((0, 0, 255), (30, 10, 40, 20))
    return image


def jpeg_bytes(exif=None):
    buffer = io.BytesIO()
    options = {"exif": exif.tobytes()} if exif is not None else {}
    sample_image().save(buffer, "JPEG", quality=95, **options)
    return buffer.getvalue()


def without_app0(data):
    (length,) = struct.unpack(">H", data[4:6])
    return data[:2] + data[4 + length :]


def big_endian_exif_jpeg(orientation=None):
    """A JPEG whose EXIF is big-endian, which Pillow does not write itself."""
    entries = [(0x010F, 2, 4, b"Ab\x00\x00")]  # Make, an ASCII value
    if orientation is not None:
        entries.append((ORIENTATION_TAG, 3, 1, struct.pack(">HH", orientation, 0)))
    tiff = b"MM\x00*" + struct.pack(">I", 8) + struct.pack(">H", len(entries))
    for tag, kind, count, value in entries:
        tiff += struct.pack(">HHI", tag, kind, count) + value
    tiff += struct.pack(">I", 0)
    payload = b"Exif\x00\x00" + tiff
    app1 = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    data = without_app0(jpeg_bytes())
    return data[:2] + app1 + data[2:]


class RotateFileTests(SimpleTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)

    def write(self, data, name="photo.jpg"):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def displayed(self, path):
        with Image.open(path) as image:
            return ImageOps.exif_transpose(image).convert("RGB")

    def assertLooksLike(self, actual, expected):
        self.assertEqual(actual.size, expected.size)
        worst = max(
            high for _, high in ImageChops.difference(actual, expected).getextrema()
        )
        self.assertLess(worst, 40)

    def assertRotates(self, data, content_type="image/jpeg"):
        for clockwise in (True, False):
            with self.subTest(clockwise=clockwise):
                path = self.write(data)
                before = self.displayed(path)
                rotate_file(path, content_type, clockwise=clockwise)
                turn = (
                    Image.Transpose.ROTATE_270
                    if clockwise
                    else Image.Transpose.ROTATE_90
                )
                self.assertLooksLike(self.displayed(path), before.transpose(turn))
                if content_type == "image/jpeg":
                    scan = data.index(b"\xff\xda")
                    new = path.read_bytes()
                    # Lossless: the compressed image data is untouched.
                    self.assertEqual(new[new.index(b"\xff\xda") :], data[scan:])
                for _ in range(3):
                    rotate_file(path, content_type, clockwise=clockwise)
                self.assertLooksLike(self.displayed(path), before)

    def test_orientation_maps_are_inverse_quarter_turns(self):
        for orientation in range(1, 9):
            self.assertEqual(ANTICLOCKWISE[CLOCKWISE[orientation]], orientation)

    def test_jpeg_without_exif(self):
        self.assertRotates(jpeg_bytes())
        self.assertRotates(without_app0(jpeg_bytes()))

    def test_jpeg_with_every_orientation(self):
        for orientation in range(1, 9):
            with self.subTest(orientation=orientation):
                exif = Image.Exif()
                exif[ORIENTATION_TAG] = orientation
                self.assertRotates(jpeg_bytes(exif))

    def test_jpeg_keeps_other_metadata(self):
        exif = Image.Exif()
        exif[0x010F] = "PhoneMaker"
        exif[0x0110] = "Model X"
        path = self.write(jpeg_bytes(exif))
        rotate_file(path, "image/jpeg")
        with Image.open(path) as image:
            saved = image.getexif()
        self.assertEqual(saved[0x010F], "PhoneMaker")
        self.assertEqual(saved[0x0110], "Model X")
        self.assertEqual(saved[ORIENTATION_TAG], 6)
        self.assertRotates(jpeg_bytes(exif))

    def test_big_endian_exif(self):
        self.assertRotates(big_endian_exif_jpeg())
        self.assertRotates(big_endian_exif_jpeg(orientation=3))

    def test_png_is_rotated_in_pixels(self):
        buffer = io.BytesIO()
        sample_image().save(buffer, "PNG")
        path = self.write(buffer.getvalue(), "frame.png")
        rotate_file(path, "image/png")
        with Image.open(path) as image:
            self.assertEqual(
                image.convert("RGB").tobytes(),
                sample_image().transpose(Image.Transpose.ROTATE_270).tobytes(),
            )
        self.assertRotates(buffer.getvalue(), "image/png")

    def test_rejects_other_formats_and_broken_files(self):
        for data, content_type in (
            (b"GIF89a", "image/gif"),
            (b"\xff\xd8photo", "image/jpeg"),
            (b"not a jpeg", "image/jpeg"),
            (b"not a png", "image/png"),
        ):
            with self.subTest(content_type=content_type, data=data):
                path = self.write(data)
                with self.assertRaises(RotationError):
                    rotate_file(path, content_type)
                self.assertEqual(path.read_bytes(), data)
