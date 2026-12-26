"""The 256-entry tables that code looks checksums up in, for any console.

A table follows from its polynomial alone, so each is computed here and found by comparing all of it. Games keep one
for their saves, their downloads or a link to a computer, and nothing else marks the bytes.
"""
from __future__ import annotations

import struct
from functools import lru_cache

# (name, bits of an entry, polynomial, whether the low bit comes first)
KINDS = (
    ('CRC-32', 32, 0xedb88320, True),
    ('CRC-32, high bit first', 32, 0x04c11db7, False),
    ('CRC-32C', 32, 0x82f63b78, True),
    ('CRC-16', 16, 0xa001, True),
    ('CRC-16, high bit first', 16, 0x8005, False),
    ('CRC-16 CCITT', 16, 0x1021, False),
    ('CRC-16 CCITT, low bit first', 16, 0x8408, True),
)
LAYOUT = 'crc-table'


def entries(bits, polynomial, low_first):
    """The table's 256 numbers: each byte's remainder."""
    top, mask, result = 1 << bits-1, (1 << bits)-1, []
    for value in range(256):
        value = value if low_first else value << bits-8
        for _ in range(8):
            if low_first:
                value = value >> 1 ^ (polynomial if value & 1 else 0)
            else:
                value = (value << 1 ^ (polynomial if value & top else 0)) & mask
        result.append(value)
    return result


@lru_cache(maxsize=1)
def _tables():
    """[(name, bytes of an entry, the table's bytes)], each in both byte orders."""
    return [(name, bits//8, struct.pack(f'{order}256{"I" if bits == 32 else "H"}', *entries(bits, polynomial, low)))
            for name, bits, polynomial, low in KINDS for order in '<>']


def regions(image, *, check=lambda: None):
    result = []
    for name, width, table in _tables():
        check()
        # Entry 0 is zero, which images are full of: look for the rest, then for it.
        at = image.find(table[width:])
        while at >= 0:
            start = at-width
            if start >= 0 and start % width == 0 and image[start:at] == table[:width]:
                result.append(dict(offset=start, size=len(table), kind='data', layout=LAYOUT, confidence='validated',
                                   label=f'{name} table', reason='All 256 entries are what the polynomial gives.'))
            at = image.find(table[width:], at+1)
    return sorted(result, key=lambda r: r['offset'])
