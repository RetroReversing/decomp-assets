"""Whole files of the "UV" filesystem: IFF FORMs holding tagged chunks.

The textures, models and sequences inside them are read by uv_textures.py, uv_models.py and uv_sequences.py. This
claims every other file (terrain, levels, lights) as a container, so its bytes are not unknown: an N64 flying game
keeps 240 KB of terrain records in one such file.
"""
from __future__ import annotations

import re
import struct

_FORM = re.compile(rb'FORM.{4}UV[A-Z0-9]{2}PAD ', re.DOTALL)
_TAG = re.compile(rb'[A-Z0-9 .]{4}')
LAYOUT = 'uv-form'


def extent(image, at):
    """The size of the FORM at `at` when its chunks fill it exactly, else None."""
    length = struct.unpack_from('>I', image, at+4)[0]
    end = at+8+length
    cursor = at+12
    if length < 12 or end > len(image):
        return None
    while cursor < end:
        if cursor+8 > end or not _TAG.fullmatch(image, cursor, cursor+4):
            return None
        size = struct.unpack_from('>I', image, cursor+4)[0]
        cursor += 8+size
    return 8+length if cursor == end else None


def regions(image, *, check=lambda: None):
    found = []
    for hit in _FORM.finditer(image):
        check()
        at = hit.start()
        if at % 4 or not (size := extent(image, at)):
            continue
        name = image[at+8:at+12].decode('ascii')
        found.append(dict(offset=at, size=size, kind='container', layout=LAYOUT, label=f'{name} file',
                          confidence='validated', reason='A FORM whose tagged chunks fill its declared length exactly.'))
    return found
