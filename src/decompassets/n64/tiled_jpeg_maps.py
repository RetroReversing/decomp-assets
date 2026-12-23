"""Maps stored as grids of JPEG tiles, with their offset tables ahead of the header.

A packed N64 combat game streams each terrain map this way, and 12 MB of them showed as unknown bytes. The layout is
one offset for every tile, the map's width and height in pixels, the word 0x40, and the body the offsets count from:
0x40 (a tile's side), the body's length, the number of columns and rows, and after a few words the first tile.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'tiled-jpeg-map'


def extent(image, body):
    """(start, size, columns, rows) of the map whose body starts at `body`, or None."""
    if body < 12 or body % 4 or body+16 > len(image):
        return None
    tile, size, columns, rows = struct.unpack_from('>4I', image, body)
    if tile != 0x40 or not (1 <= columns <= 256 and 1 <= rows <= 256) or not 0x100 <= size <= len(image)-body:
        return None
    width, height, marker = struct.unpack_from('>3I', image, body-12)
    start = body-12-4*columns*rows
    if (width, height, marker) != (64*columns, 64*rows, 0x40) or start < 0:
        return None
    table = struct.unpack_from(f'>{columns*rows}I', image, start)
    if any(offset >= size for offset in table) or len(set(table)) < min(columns, rows):
        return None
    if b'\xff\xd8\xff' not in image[body+16:body+0x100]:
        return None
    return start, body+size-start, columns, rows


def regions(image, *, check=lambda: None):
    found, end = [], 0
    # The header's tile word and a body length under 16 MiB.
    for match in re.finditer(rb'(?=\x00\x00\x00\x40\x00)', image):
        body = match.start()
        if body < end:
            continue
        check()
        entry = extent(image, body)
        if not entry:
            continue
        start, size, columns, rows = entry
        if start < end:
            continue
        found.append(dict(offset=start, size=size, kind='image', layout=LAYOUT,
                          label=f'JPEG tiled map {columns}×{rows}', confidence='validated',
                          reason='One offset for every tile of the header\'s grid, each inside the body, after the map\'s '
                                 'size in pixels; the body begins with a JPEG tile.'))
        end = start+size
    return found
