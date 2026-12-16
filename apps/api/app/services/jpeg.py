"""Is this a real, complete JPEG? A structure check with no image library.

Walks the marker segments to the start of the image data, requires a frame
header with a non-zero size, and an end-of-image marker after the image
data (a cut-off upload has none). It only reads the bytes.
"""

from dataclasses import dataclass

# Start-of-frame markers (baseline, progressive, lossless, arithmetic).
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
_SOS = 0xDA
_EOI = 0xD9
# Markers with no length after them.
_STANDALONE = {0x01, *range(0xD0, 0xD8)}


class NotJpeg(ValueError):
    pass


@dataclass(frozen=True)
class JpegInfo:
    width: int
    height: int


def inspect_jpeg(data: bytes) -> JpegInfo:
    if not data.startswith(b"\xff\xd8\xff"):
        raise NotJpeg("It does not start like a JPEG.")
    size: tuple[int, int] | None = None
    i = 2
    n = len(data)
    while i < n:
        if data[i] != 0xFF:
            raise NotJpeg(f"Unexpected data at byte {i}.")
        while i < n and data[i] == 0xFF:  # fill bytes
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker == _EOI:
            raise NotJpeg("It ends before any image data.")
        if marker in _STANDALONE:
            continue
        if i + 2 > n:
            break
        length = int.from_bytes(data[i : i + 2], "big")
        if length < 2 or i + length > n:
            raise NotJpeg("It is cut off inside a header.")
        if marker in _SOF:
            if length < 8:
                raise NotJpeg("Its frame header is too short.")
            height = int.from_bytes(data[i + 3 : i + 5], "big")
            width = int.from_bytes(data[i + 5 : i + 7], "big")
            if not width or not height:
                raise NotJpeg("Its frame header has no size.")
            size = (width, height)
        if marker == _SOS:
            if size is None:
                raise NotJpeg("Image data starts before the frame header.")
            if data.find(b"\xff\xd9", i + length) == -1:
                raise NotJpeg("It is cut off: there is no end-of-image marker.")
            return JpegInfo(*size)
        i += length
    raise NotJpeg("It is cut off before the image data.")
