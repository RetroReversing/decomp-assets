"""LZSS streams headed by the magic and a little-endian expanded size, as one level-based engine stores its files.

Flag bits are read most significant first: 1 is a literal byte, 0 a little-endian word whose top 11 bits place the
match in a 2 KiB window and whose low 5 bits give its length less two. The layout is read from the game's own reader.
The extent is wherever the stated number of bytes has been produced, which needs no window, so a scan stays cheap.
"""
import re
import struct

LAYOUT = 'sized-lzss'
MAX_EXPANDED = 16*1024*1024
MIN_EXPANDED = 16


def consumed(image, start, expanded):
    """Bytes of the stream at `start` that produce `expanded` bytes, or None when it runs out or overshoots."""
    at, made, mask, flags, end = start, 0, 0, 0, len(image)
    while made < expanded:
        mask >>= 1
        if not mask:
            if at >= end:
                return None
            mask, flags, at = 0x80, image[at], at+1
        if flags & mask:
            made, at = made+1, at+1
        else:
            if at+2 > end:
                return None
            made, at = made+(image[at] & 31)+2, at+2
    return at-start if made == expanded and at <= end else None


def regions(image, *, check=lambda: None, **kwargs):
    result = []
    reached = 0
    for match in re.finditer(b'LZSS', image):
        start = match.start()
        if start < reached or start % 4 or start+8 > len(image):
            continue
        check()
        expanded, = struct.unpack_from('<I', image, start+4)
        if not MIN_EXPANDED <= expanded <= MAX_EXPANDED:
            continue
        used = consumed(image, start+8, expanded)
        if used is None:
            continue
        reached = start+8+used
        result.append(dict(offset=start, size=8+used, kind='compressed', layout=LAYOUT, confidence='validated',
                           label=f'LZSS stream ({expanded:,} bytes expanded)', expanded_size=expanded,
                           reason='The magic and size head a stream that produces exactly that many bytes.'))
    return result
