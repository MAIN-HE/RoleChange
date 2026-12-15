"""Synthetic image fixtures only. No user assets, service, credentials or camera."""
from io import BytesIO
from random import Random
import unittest

from PIL import Image

from server.jpeg_reference import compact_jpeg
from server.library import normalize


def fixture(size=(189, 163), mode="RGB", **kwargs):
    width, height = size
    pixels = Random(37).randbytes(width * height * len(mode))
    image = Image.frombytes(mode, size, pixels)
    stream = BytesIO()
    image.save(stream, "JPEG", quality=83, **kwargs)
    return stream.getvalue()


def segment(marker, payload):
    return bytes((255, marker)) + (len(payload) + 2).to_bytes(2, "big") + payload


class JpegReferenceTests(unittest.TestCase):
    def check_compact(self, raw):
        source = BytesIO(raw)
        png, _ = normalize(source)
        source.seek(len(raw))
        output = compact_jpeg(source, png)
        self.assertLess(len(output), len(png))
        self.assertTrue(output.startswith(b'\xff\xd8'))
        self.assertTrue(output.endswith(b'\xff\xd9'))
        with Image.open(BytesIO(output)) as jpeg, Image.open(BytesIO(png)) as normalized:
            self.assertEqual(jpeg.format, 'JPEG')
            self.assertEqual(jpeg.size, normalized.size)
            self.assertEqual(jpeg.tobytes(), normalized.tobytes())
            self.assertEqual(jpeg.applist, [('APP0', b'JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00')])
            self.assertFalse(jpeg.getexif())
        return output

    def test_exact_pixel_quantization_and_entropy_preservation(self):
        for sampling in [0, 1, 2]:
            for optimize in [False, True]:
                with self.subTest(sampling=sampling, optimize=optimize):
                    raw = fixture(subsampling=sampling, optimize=optimize)
                    self.assertEqual(self.check_compact(raw), raw)

    def test_strips_exif_xmp_icc_comments_extra_app_thumbnail_and_trailing_payload(self):
        exif = Image.Exif()
        exif[274] = 1
        exif[315] = 'test-secret-author'
        raw = fixture(exif=exif, dpi=(300, 300), icc_profile=b'test-secret-profile',
                      comment=b'test-secret-comment', xmp=b'test-secret-xmp')
        extra = segment(0xED, b'test-secret-photoshop\xff\xd9') + segment(0xEF, b'test-secret-app')
        extra += segment(0xE0, b'JFXX\x00\x10test-secret-thumbnail')
        raw = raw[:2] + extra + raw[2:] + b'test-secret-trailer' + fixture((16, 16))
        cleaned = self.check_compact(raw)
        self.assertNotIn(b'test-secret', cleaned)
        self.assertEqual(cleaned, fixture())

    def test_rotation_and_mirroring_fall_back_even_at_equal_dimensions(self):
        for orientation in range(2, 9):
            exif = Image.Exif()
            exif[274] = orientation
            source = BytesIO(fixture((181, 181), exif=exif))
            png, _ = normalize(source)
            self.assertIs(compact_jpeg(source, png), png)

    def test_reject_changed_pixels_even_when_size_is_unchanged(self):
        source = BytesIO(fixture())
        png, _ = normalize(source)
        with Image.open(BytesIO(png)) as original:
            changed = BytesIO()
            pixel = original.getpixel((0, 0))
            original.putpixel((0, 0), (pixel[0] ^ 1, pixel[1], pixel[2]))
            original.save(changed, 'PNG')
        modified = changed.getvalue()
        self.assertIs(compact_jpeg(source, modified), modified)

    def test_restart_intervals_roundtrip_and_wrap_the_marker_number(self):
        for args in [{'restart_marker_blocks': 1}, {'restart_marker_blocks': 3},
                     {'restart_marker_blocks': 13}, {'restart_marker_rows': 2, 'optimize': True}]:
            raw = fixture(**args)
            self.assertIn(b'\xff\xdd\x00\x04', raw)
            self.assertIn(b'\xff\xd0', raw)
            self.assertEqual(self.check_compact(raw), raw)

    def test_exif_camera_order_with_tables_after_frame_header(self):
        exif = Image.Exif()
        exif[274] = 1
        exif[315] = 'test-secret-author'
        raw = fixture(restart_marker_rows=1, exif=exif)
        chunks = {}
        pos = 2
        while raw[pos + 1] != 0xDA:
            end = pos + 2 + int.from_bytes(raw[pos + 2:pos + 4], 'big')
            chunks.setdefault(raw[pos + 1], []).append(raw[pos:end])
            pos = end
        raw = (raw[:2] + chunks[0xE1][0] + segment(0xED, b'test-secret-description') +
               b''.join(item for tag in (0xC0, 0xC4, 0xDB, 0xDD) for item in chunks[tag]) + raw[pos:])
        output = self.check_compact(raw)
        self.assertNotIn(b'test-secret', output)
        self.assertEqual(output[20:], raw[raw.index(b'\xff\xc0'):])

    def test_restart_count_sequence_and_alignment_are_mandatory(self):
        raw = fixture(restart_marker_blocks=9)
        png, _ = normalize(BytesIO(raw))
        dri = raw.index(b'\xff\xdd')
        first = raw.index(b'\xff\xd0')
        for malformed in [
            raw[:dri] + raw[dri + 6:],
            raw[:dri] + raw[dri:dri + 6] + raw[dri:],
            raw[:dri + 4] + b'\x00\x08' + raw[dri + 6:],
            raw[:first] + b'\xff\xd1' + raw[first + 2:],
            raw[:first] + raw[first + 2:],
            raw[:first] + b'appended' + raw[first:],
            raw[:first] + b'\xff\xd9',
            raw[:-2] + b'\xff\xd0\xff\xd9',
        ]:
            self.assertIs(compact_jpeg(BytesIO(malformed), png), png)

    def test_resize_padding_progressive_and_non_rgb_use_png(self):
        for opts in [{'size': (1550, 401)}, {'size': (250, 59)}, {'size': (55, 242)},
                     {'mode': 'L'}, {'mode': 'CMYK'}, {'progressive': True}]:
            with self.subTest(**opts):
                source = BytesIO(fixture(**opts))
                png, _ = normalize(source)
                self.assertIs(compact_jpeg(source, png), png)

    def test_unsupported_markers_hidden_entropy_bytes_and_truncations(self):
        raw = fixture()
        png, _ = normalize(BytesIO(raw))
        for malformed in [
            raw[:-2], raw[:-20] + b'\xff\xd9', raw[:-2] + b'private-data' + raw[-2:],
            raw[:2] + segment(0xE2, b'MPF\x00unsupported') + raw[2:],
            raw[:2] + segment(0xDB, b'\x00' + b'\x01' * 64) + raw[2:],
            raw[:2] + segment(0xCC, b'unknown') + raw[2:],
            raw[:2] + b'\xff\xe0\x00\x01' + raw[2:],
            raw[:2] + b'\xff\xfe\xff\xff' + raw[2:],
            b'not-an-image', b'', png,
        ]:
            self.assertIs(compact_jpeg(BytesIO(malformed), png), png)

    def test_skip_ineligible_lengths_before_reading(self):
        class Guarded(BytesIO):
            read_called = False

            def read(self, *_):
                self.read_called = True
                raise AssertionError('unnecessary read')

        for size, threshold in [(1024, 1024), (1025, 1024), (2097153, 2097154)]:
            source = Guarded(b'x' * size)
            png = b'X' * threshold
            self.assertIs(compact_jpeg(source, png), png)
            self.assertFalse(source.read_called)

    def test_seek_and_decode_failures_are_safe(self):
        raw = fixture()
        png, _ = normalize(BytesIO(raw))
        invalid = b'bad' * len(png)
        self.assertIs(compact_jpeg(BytesIO(raw), invalid), invalid)
        source = BytesIO(raw)
        source.close()
        self.assertIs(compact_jpeg(source, png), png)


if __name__ == '__main__':
    unittest.main()
