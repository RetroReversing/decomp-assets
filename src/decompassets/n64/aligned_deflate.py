"""Raw-deflate streams stored on 16-byte boundaries with no header, whose expanded sizes the program lists.

A game that knows where each file goes keeps only a table of expanded sizes: the streams carry no header and
nothing names their offsets. One is accepted when it follows zero padding or another stream, ends cleanly, shrinks
its data and expands to a size some word of the image states, and only when the image holds several such streams.
"""
import sys
import zlib
from array import array

MAX_EXPANDED = 4 * 1024 * 1024
MIN_EXPANDED = 512
MIN_STREAMS = 8
MAX_TOTAL = 256 * 1024 * 1024
CHUNK = 1024


def _words(image):
    words = array('I', image[:len(image) & ~3])
    if sys.byteorder == 'little':
        words.byteswap()
    return set(words)


def stream(image, at):
    """(stored bytes, expanded bytes) for a dynamic-block raw-deflate stream at `at`, or None."""
    head = image[at:at + 2]
    # A final or non-final dynamic block with legal table sizes: what a compressor writes for any file this large.
    if len(head) < 2 or head[0] & 6 != 4 or head[0] >> 3 > 29 or head[1] & 31 > 29:
        return None
    decoder, cursor, total = zlib.decompressobj(-15), at, 0
    try:
        while not decoder.eof and cursor < len(image) and total <= MAX_EXPANDED:
            chunk = image[cursor:cursor + CHUNK]
            total += len(decoder.decompress(chunk, MAX_EXPANDED + 1 - total))
            cursor += len(chunk)
    except zlib.error:
        return None
    size = cursor - len(decoder.unused_data) - at
    if not decoder.eof or not MIN_EXPANDED <= total <= MAX_EXPANDED or total <= size:
        return None
    return size, total


def _candidates(image):
    """16-byte boundaries that follow a zero byte: where padding leaves the next file."""
    before = bytes(image[15::16])
    index = before.find(0)
    while index >= 0:
        yield (index + 1) * 16
        index = before.find(0, index + 1)


def regions(image, *, check=lambda: None, **kwargs):
    found, end, spent, words = [], 0, 0, None
    for count, start in enumerate(_candidates(image)):
        if count % 4096 == 0:
            check()
        at = start
        while at >= end and spent <= MAX_TOTAL and (hit := stream(image, at)):
            words = _words(image) if words is None else words
            if hit[1] not in words:
                break
            spent += hit[1]
            found.append((at, *hit))
            end = at + hit[0]
            at = (end + 15) & ~15  # the next file, when this one ended too near the boundary to leave padding
    if len(found) < MIN_STREAMS:
        return []
    return [dict(offset=at, size=size, kind='compressed', layout='aligned-deflate', provider='aligned-deflate',
                 label='Deflated file (size listed by the program)', confidence='validated',
                 resource_fields=dict(size=size, expanded=expanded),
                 reason='A 16-byte-aligned stream that ends cleanly and expands to a size the image states, '
                        'one of several in this image.')
            for at, size, expanded in found]
