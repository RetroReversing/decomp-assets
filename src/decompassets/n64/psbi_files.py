"""`PSBI` files: a header of chained compressed lumps.

After the magic come the header's size (the first lump's offset), that lump's packed and unpacked sizes, then
(offset, packed size, unpacked size) for each further lump; each starts on the word after the one before. An N64
shooter keeps its 30 levels this way, back to back (7.5 MB), in a codec this module does not decode.
"""
from __future__ import annotations

import struct

LAYOUT = 'psbi-file'
_MIN_LUMPS = 4


def lumps(image, at):
    """[(offset, packed, unpacked)] of the file at `at`, or None."""
    if at+16 > len(image):
        return None
    header = int.from_bytes(image[at+4:at+8], 'big')
    words = (header-8)//4
    if header % 4 or not 16 <= header <= 4096 or (words-2) % 3 or at+header > len(image):
        return None
    values = struct.unpack_from(f'>{words}I', image, at+8)
    records = [(header, values[0], values[1])]+[values[i:i+3] for i in range(2, words, 3)]
    position = header
    for offset, packed, size in records:
        if offset != position or not packed or not size or at+offset+packed > len(image):
            return None
        position = (offset+packed+3) & ~3
    return records if len(records) >= _MIN_LUMPS else None


def regions(image, *, check=lambda: None):
    found, position = [], 0
    while (at := image.find(b'PSBI', position)) >= 0:
        position = at+4
        if at % 4:
            continue
        check()
        records = lumps(image, at)
        if records is None:
            continue
        offset, packed, _ = records[-1]
        end = min((at+offset+packed+3) & ~3, len(image))
        found.append(dict(offset=at, size=end-at, kind='data', layout=LAYOUT, confidence='validated',
                          label=f'PSBI file ({len(records)} compressed lumps)',
                          reason="Every lump starts where the header's sizes put it, one after the other."))
        position = end
    return found
