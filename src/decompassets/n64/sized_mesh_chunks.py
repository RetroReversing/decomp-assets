"""Display-list chunks behind a 16-byte header of size, version and the word 0xBEADC0DE.

An N64 strategy game keeps its models in hundreds of these; over 400 KB showed as unknown bytes. The header is a zero
word, the chunk's size counted from the version word, the version and the marker. The next chunk's header follows the
last byte, or the chunk ends with the display list's own end command.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'sized-mesh-chunk'
_MARK = b'\xbe\xad\xc0\xde'
_END = b'\xdf\0\0\0\0\0\0\0'


def chunk(image, at):
    """The length of the chunk whose zero word is at `at`, or None."""
    if at < 0 or at % 4 or at+16 > len(image) or image[at+12:at+16] != _MARK:
        return None
    zero, size, version = struct.unpack_from('>3I', image, at)
    if zero or version > 0xff or not 16 <= size <= 0x100000 or size % 8 or at+8+size > len(image):
        return None
    end = at+8+size
    following = image[end+12:end+16] == _MARK and not any(image[end:end+4])
    if not following and image[end-8:end] != _END:
        return None
    return end-at


def regions(image, *, check=lambda: None):
    found = []
    for match in re.finditer(re.escape(_MARK), image):
        check()
        at = match.start()-12
        length = chunk(image, at)
        if length:
            found.append(dict(offset=at, size=length, kind='3d model', layout=LAYOUT, label='Display-list chunk',
                              confidence='validated',
                              reason='A marked header gives the size, and the next header or the display list\'s end '
                                     'command sits where it says.'))
    return found
