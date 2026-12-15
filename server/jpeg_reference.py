"""Optional Xmax optimization for an already validated and normalized reference.

Never pass through the original file. Only copy the baseline coding segments and
one complete scan. Unsupported structures keep the existing, metadata-free PNG.
"""
from io import BytesIO
import re

from PIL import Image


_JFIF = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
_END_SCAN = re.compile(b"\xff(?!\x00)")


def _check(condition):
    if not condition:
        raise ValueError("Unsupported baseline JPEG")


def _huffman_tables(payload, tables):
    """Build prefix lookups for checking scan length, without decoding pixel values."""
    _check(payload)
    while payload:
        tag = payload[0]
        _check(tag in (0, 1, 16, 17) and tag not in tables and len(payload) >= 17)
        counts = payload[1:17]
        size = sum(counts)
        symbols = payload[17:17 + size]
        _check(size and len(set(symbols)) == size)
        payload = payload[17 + size:]
        table = [None] * 65536
        pos = index = 0
        for width, count in enumerate(counts, 1):
            span = 1 << (16 - width)
            _check(pos + span * count < 65536)  # The all-ones code is reserved.
            for _ in range(count):
                symbol = symbols[index]
                index += 1
                extra = symbol & 15
                if tag < 16:
                    _check(symbol <= 11)
                else:
                    _check(symbol in (0, 240) or 1 <= extra <= 10)
                # A zero symbol ends the AC block, 0xF0 skips sixteen zeros.
                step = (symbol >> 4) + 1 if symbol else 0
                table[pos:pos + span] = [(width + extra, step)] * span
                pos += span
        tables[tag] = table


def _check_scan(scan, blocks, count):
    """Refuse hidden bytes between the last coefficient and EOI or restart.

    JPEG decoders may tolerate trailing material inside a scan. Count exactly
    the expected blocks and permit only the final byte's one-bit padding.
    """
    data = scan.replace(b"\xff\x00", b"\xff")
    length = len(data) * 8
    data += b"\xff\xff\xff"
    bit = 0
    for _ in range(count):
        for dc, ac in blocks:
            table = dc
            coefficient = 0
            while coefficient < 64:
                offset = bit >> 3
                prefix = ((data[offset] << 16) | (data[offset + 1] << 8) | data[offset + 2]) >> (8 - (bit & 7))
                entry = table[prefix & 0xffff]
                _check(entry is not None)
                skip, run = entry
                bit += skip
                if coefficient == 0:
                    coefficient, table = 1, ac
                elif run:
                    coefficient += run
                else:
                    break
            _check(coefficient <= 64)
    _check(0 <= length - bit < 8)
    pad = (1 << (length - bit)) - 1
    _check(data[-4] & pad == pad)


def _scan_end(raw, pos, blocks, remaining, interval):
    """A restart resets predictors and byte alignment after exactly DRI MCUs."""
    restart = 0
    while remaining:
        marker = _END_SCAN.search(raw, pos)
        _check(marker and marker.start() + 1 < len(raw))
        count = min(interval or remaining, remaining)
        _check_scan(raw[pos:marker.start()], blocks, count)
        remaining -= count
        code = raw[marker.start() + 1]
        _check(code == (0xD0 + restart if remaining else 0xD9))
        pos = marker.start() + 2
        restart = (restart + 1) % 8
    return pos


def _strip(raw, width, height):
    result = bytearray(_JFIF)
    quant, tables = set(), {}
    frame = interval = None
    pos = 2
    for _ in range(128):
        _check(pos + 4 <= len(raw) and raw[pos] == 255)
        marker = raw[pos + 1]
        end = pos + 2 + int.from_bytes(raw[pos + 2:pos + 4], 'big')
        _check(pos + 4 <= end <= len(raw))
        segment = raw[pos:end]
        body = segment[4:]
        pos = end
        if 0xE0 <= marker <= 0xEF or marker == 0xFE:
            # APPn and COM can contain locations, dates, thumbnails, or arbitrary text.
            _check(not (marker == 0xE2 and body.startswith(b'MPF\x00')))
            continue
        if marker == 0xDB:  # 8-bit quantization tables
            _check(len(body) in (65, 130))
            for i in range(0, len(body), 65):
                _check(body[i] in (0, 1) and body[i] not in quant and all(body[i + 1:i + 65]))
                quant.add(body[i])
        elif marker == 0xC0:  # SOF0, standard component order and sampling
            _check(frame is None and len(body) == 15 and body[0] == 8 and body[5] == 3)
            _check(int.from_bytes(body[1:3], 'big') == height and int.from_bytes(body[3:5], 'big') == width)
            _check(body[6::3] == b'\x01\x02\x03' and body[7] in (0x11, 0x21, 0x12, 0x22))
            _check(body[10] == body[13] == 0x11)
            frame = body
        elif marker == 0xC4:
            _huffman_tables(body, tables)
        elif marker == 0xDD:
            _check(len(body) == 2 and interval is None)
            interval = int.from_bytes(body, 'big')
        elif marker == 0xDA:  # Exactly one interleaved sequential scan.
            _check(frame is not None and quant == set(frame[8::3]))
            _check(len(body) == 10 and body[:7:2] == b'\x03\x00\x11\x11')
            _check(body[1:7:2] == b'\x01\x02\x03' and body[7:] == b'\x00\x3f\x00')
            _check(tables.keys() == {0, 1, 16, 17})
            horizontal, vertical = frame[7] >> 4, frame[7] & 15
            columns = (width - 1) // (8 * horizontal) + 1
            rows = (height - 1) // (8 * vertical) + 1
            blocks = [(tables[0], tables[16])] * (horizontal * vertical) + [(tables[1], tables[17])] * 2
            end = _scan_end(raw, pos, blocks, rows * columns, interval)
            result.extend(segment)
            result.extend(raw[pos:end])
            return bytes(result)
        else:
            raise ValueError("Unsupported JPEG segment")
        result.extend(segment)
    raise ValueError("Too many JPEG segments")


def compact_jpeg(source, normalized_png: bytes) -> bytes:
    """Return a smaller, pixel-identical baseline JPEG, or the original normalized PNG."""
    try:
        source.seek(0, 2)
        size = source.tell()
        source.seek(0)
        if size >= len(normalized_png) or not 0 < size <= 2 * 1024**2:
            return normalized_png
        raw = source.read(size + 1)
        if len(raw) != size or not raw.startswith(b'\xff\xd8'):
            return normalized_png
        with Image.open(BytesIO(normalized_png), formats=('PNG',)) as normalized:
            width, height = normalized.size
            _check(normalized.mode == 'RGB' and not normalized.is_animated)
            _check(max(width, height) <= min(1536, min(width, height) * 4))
            candidate = _strip(raw, width, height)
            _check(len(candidate) < len(normalized_png))
            with Image.open(BytesIO(raw), formats=('JPEG',)) as original:
                _check(original.format == 'JPEG' and original.mode == 'RGB' and original.size == normalized.size)
                _check(getattr(original, 'n_frames', 1) == 1 and original.getexif().get(274, 1) == 1)
            with Image.open(BytesIO(candidate), formats=('JPEG',)) as decoded:
                _check(decoded.mode == 'RGB' and decoded.size == normalized.size)
                _check(decoded.tobytes() == normalized.tobytes())
            return candidate
    except Exception:
        # This is an optional size optimization. Do not surface parser metadata
        # or interrupt submission of the already validated normalized image.
        return normalized_png
