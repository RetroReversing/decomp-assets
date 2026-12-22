"""Tables of 4, 8 and 16-bit images stored raw or as ring-buffer LZSS streams.

Each 20-byte record is a format, an offset from the first record of the first table, the stored and decoded sizes,
the width, height and a flag word. An N64 platformer keeps 2.7 MB of pictures this way, in many tables that share one base.
A record is claimed only when its stored bytes decode to exactly the size its width and height give.
"""
from __future__ import annotations

import re
import struct

from . import lzss_boot

LAYOUT = 'lzss-image-table'
_RECORD = struct.Struct('>IIIIBBH')
_MIN_RUN = 8
_MAX_RECORDS = 16384
_MAX_DECODED = 32*1024*1024
# Format, then a zero-led offset and sizes, then a non-zero width and height: a cheap first filter.
_PLAUSIBLE = re.compile(rb'(?=\x00\x00\x00[\x01-\x3f]\x00.{3}\x00\x00.{2}\x00\x00.{2}[^\x00]{2})', re.DOTALL)


def _record(image, at):
    if at+_RECORD.size > len(image):
        return None
    kind, offset, stored, decoded, width, height, _flags = _RECORD.unpack_from(image, at)
    pixels = width*height
    if not 0 < kind < 64 or decoded not in ((pixels+1)//2, pixels, pixels*2) or not 0 < stored <= decoded:
        return None
    return kind, offset, stored, decoded, width, height


def _runs(image, check):
    """Each run of at least eight records, as (first record, records)."""
    end = 0
    for count, hit in enumerate(_PLAUSIBLE.finditer(image)):
        if not count % 4096:
            check()
        start = at = hit.start()
        if start % 4 or start < end:
            continue
        records = []
        while record := _record(image, at):
            records.append(record)
            at += _RECORD.size
        if len(records) >= _MIN_RUN:
            yield start, records
            end = at


def regions(image, *, check=lambda: None):
    runs = list(_runs(image, check))
    if not runs or sum(len(records) for _, records in runs) > _MAX_RECORDS:
        return []
    base = runs[0][0]
    if sum(record[3] for _, records in runs for record in records) > _MAX_DECODED:
        return []
    found, seen, failed = [], set(), 0
    for start, records in runs:
        for index, (_, offset, stored, decoded, width, height) in enumerate(records):
            check()
            at = base+offset
            if at in seen:
                continue
            seen.add(at)
            data = image[at:at+stored]
            if len(data) != stored or stored != decoded and lzss_boot.decode(data, decoded) is None:
                failed += 1
                continue
            compressed = stored != decoded
            found.append(dict(offset=at, size=stored, kind='compressed' if compressed else 'image', layout=LAYOUT,
                              label=f'{"Packed " if compressed else ""}{round(decoded*8/(width*height))}-bit image {width}×{height}',
                              confidence='validated' if compressed else 'tentative', expanded_size=decoded,
                              reason=('Its table record\'s stored bytes decode to exactly the size its width and height give.'
                                      if compressed else 'A table record places an image of this size here, stored raw.')))
            # The next stream starts on an even address; the byte between is zero.
            if stored % 2 and image[at+stored:at+stored+1] == b'\0':
                found.append(dict(offset=at+stored, size=1, kind='padding', layout=LAYOUT, label='Alignment',
                                  confidence='validated', reason='The zero byte up to the next even address.'))
    # A wrong base decodes almost nothing; a table set that mostly fails is not this format.
    if failed*20 > len(seen) or not any(row['kind'] == 'compressed' for row in found):
        return []
    for start, records in runs:
        found.append(dict(offset=start, size=len(records)*_RECORD.size, kind='data', layout=LAYOUT,
                          label=f'Image table ({len(records):,} records)', confidence='validated',
                          reason='Records of format, offset, stored size, decoded size, width and height.'))
    return found
