"""Packages of compressed members listed by (offset, method, unpacked size, stored size) records.

Two N64 racing games keep their levels and pictures in hundreds of these; over a megabyte of each showed as unknown
bytes. A package is the number of members, a zero word, the records and then the members. Offsets count from the
number, so the first member starts right after the last record. The method is a four-letter name: "LZSS", or "LHUF"
where the members are also Huffman coded.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'lzss-record-archive'
_METHODS = (b'LZSS', b'LHUF')


def records(image, at):
    """The (offset, unpacked, stored) records of the package at `at`, or None."""
    if at < 0 or at % 4 or at+24 > len(image):
        return None
    count, zero = struct.unpack_from('>II', image, at)
    if zero or not 1 <= count <= 8192 or at+8+16*count > len(image):
        return None
    rows, end = [], 8+16*count
    for i in range(count):
        offset, magic, unpacked, stored = struct.unpack_from('>I4sII', image, at+8+16*i)
        if (magic not in _METHODS or not stored or not unpacked or offset < end or offset-end > 15
                or at+offset+stored > len(image)):
            return None
        rows.append((offset, unpacked, stored, magic.decode('ascii')))
        end = offset+stored
    return rows


def regions(image, *, check=lambda: None):
    found, end = [], 0
    for match in re.finditer(b'LZSS|LHUF', image):
        # The first record's magic: the count is 12 bytes before it.
        at = match.start()-12
        if at < end:
            continue
        check()
        rows = records(image, at)
        if not rows:
            continue
        end = at+rows[-1][0]+rows[-1][2]
        found.append(dict(offset=at, size=8+16*len(rows), kind='container', layout=LAYOUT,
                          label=f'Compressed package directory ({len(rows):,} members)', confidence='validated',
                          reason='Every record starts its member where the one before it ends, and the first starts '
                                 'right after the records.'))
        following = [row[0] for row in rows[1:]]+[end-at]
        for index, ((offset, unpacked, stored, method), limit) in enumerate(zip(rows, following)):
            found.append(dict(offset=at+offset, size=limit-offset, kind='archive file', layout=LAYOUT,
                              label=f'{method} member {index}', confidence='validated',
                              reason=f'A package record places it: {stored:,} bytes, {unpacked:,} unpacked.'))
    return found
