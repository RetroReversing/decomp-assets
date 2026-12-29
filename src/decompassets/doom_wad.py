"""WAD files of the Doom family, stored whole inside a game's image.

A `PWAD` or `IWAD` starts with a lump count and the offset of its directory, and each directory entry is a lump's
offset, size and eight-character name. A game built on such an engine keeps one WAD a level (vertices, lines,
sectors, things), so its levels showed as hundreds of kilobytes of unexplained data. A WAD is accepted only when the
whole directory holds: names in the WAD character set, and every lump between the header and the directory without
overlapping another.
"""
from __future__ import annotations

import re
import struct

HEADER, ENTRY, MAX_LUMPS = 12, 16, 10000
NAME = re.compile(rb'[A-Z0-9_\[\]\\\-]{1,8}\0*\Z')
MAGIC = re.compile(rb'[IP]WAD')
THINGS = 'THINGS'
GEOMETRY = frozenset('VERTEXES LINEDEFS SIDEDEFS SEGS SSECTORS NODES SECTORS REJECT BLOCKMAP'.split())


def read(image, start):
    """(lumps, directory offset, end) of the WAD at `start`, offsets from `start`; None when it isn't one.

    A lump is (offset, size, name). `end` is past the directory.
    """
    if start+HEADER > len(image) or not MAGIC.match(image, start):
        return None
    count, directory = struct.unpack_from('<II', image, start+4)
    end = directory+count*ENTRY
    if not 0 < count <= MAX_LUMPS or directory < HEADER or start+end > len(image):
        return None
    lumps, spans = [], []
    for at in range(start+directory, start+end, ENTRY):
        offset, size, name = struct.unpack_from('<II8s', image, at)
        if not NAME.match(name) or size and not (HEADER <= offset and offset+size <= directory):
            return None
        lumps.append((offset, size, name.rstrip(b'\0').decode('ascii')))
        if size:
            spans.append((offset, offset+size))
    spans.sort()
    if not spans or any(b > c for (_, b), (c, _) in zip(spans, spans[1:])):
        return None
    return lumps, directory, end


def regions(image, *, check=lambda: None):
    """The header, lumps and directory of every WAD in `image`."""
    result, past = [], 0
    for match in MAGIC.finditer(image):
        start = match.start()
        if start < past or start % 4:
            continue
        check()
        if not (wad := read(image, start)):
            continue
        lumps, directory, end = wad
        past = start+end
        where = f'WAD at {start:#x}'
        reason = f'A lump of the {where}, whose directory of {len(lumps)} entries agrees with itself.'
        result.append(dict(offset=start, size=HEADER, kind='container', confidence='validated',
                           label=f'{image[start:start+4].decode()} header ({len(lumps)} lumps)', reason=reason))
        for offset, size, name in lumps:
            if size:
                kind = 'object placements' if name == THINGS else 'world grid' if name in GEOMETRY else 'archive file'
                result.append(dict(offset=start+offset, size=size, kind=kind, confidence='validated',
                                   label=f'{where}: {name}', archive_path=f'{where}/{name}', reason=reason))
        result.append(dict(offset=start+directory, size=end-directory, kind='container', confidence='validated',
                           label=f'{where} directory', reason=reason))
    return result
