"""Raw-deflate files behind an eight-byte header that states the expanded size twice.

The header is the size as a big-endian word, its low half again little-endian, a small version byte and 0x12.
A file is recognised only when its stream ends and expands to exactly the stated size.
"""
import re
import zlib

HEADER = re.compile(rb'(?=\x00[\x00-\x3f](.)(.)\2\1[\x00-\x03]\x12)', re.DOTALL)
MAX_EXPANDED = 4 * 1024 * 1024
MIN_EXPANDED = 64
MAX_TOTAL = 256 * 1024 * 1024
CHUNK = 4096


def stream(image, at):
    """The file at `at`: dict(size, expanded), or None."""
    expanded = int.from_bytes(image[at:at + 4], 'big')
    if not MIN_EXPANDED <= expanded <= MAX_EXPANDED:
        return None
    decoder, cursor, total = zlib.decompressobj(-15), at + 8, 0
    try:
        while not decoder.eof and cursor < len(image) and total <= expanded:
            chunk = image[cursor:cursor + CHUNK]
            total += len(decoder.decompress(chunk, expanded + 1 - total))
            cursor += len(chunk)
    except zlib.error:
        return None
    if not decoder.eof or total != expanded:
        return None
    return dict(size=cursor - len(decoder.unused_data) - at, expanded=expanded)


def regions(image, *, check=lambda: None, **kwargs):
    result, end, spent = [], 0, 0
    for match in HEADER.finditer(image):
        at = match.start()
        if at < end:
            continue
        check()
        found = stream(image, at)
        if not found:
            continue
        spent += found['expanded']
        if spent > MAX_TOTAL:
            break
        end = at + found['size']
        result.append(dict(offset=at, size=found['size'], kind='compressed', layout='doubled-size-deflate',
                           provider='doubled-size-deflate', label='Deflated file with a size header',
                           confidence='validated', resource_fields=found,
                           reason='The stream ends and expands to exactly the size its header states twice.'))
    return result
