"""Pucrunch streams: Pasi Ojala's packer for the C64, whose GBA unpacker small games and cartridge tools use.

A stream has a header of 16 bytes and a table of the commonest run bytes, then bits read from the top of each byte:

    0  u16  where the packed bytes would start in the C64's memory
    2       'pu'
    4  u16  where they would end, less 0x100
    6  u8   the first escape code
    7  u16  the address it unpacks to on a C64; the GBA's unpacker ignores it
    9  u8   how many bits an escape has
   10  u8   the longest length code in bits, plus one; 11 u8: 1 << that length
   12  u8   extra bits of a copy's distance
   13  u16  the address to run
   15  u8   how many run bytes the table lists, and the table

The two addresses give the packed size, so a stream is accepted only when it unpacks to its end mark having read
exactly that many bytes. No pointer to it is needed.
"""
from __future__ import annotations

import re
import struct

from .. import formats
from . import pictures, screen_maps

LAYOUT, IMAGE = 'gba-pucrunch', 'gba-pucrunch-picture'
MAX_SIZE, MAX_TOTAL, MAX_STREAMS = 0x40000, 1 << 24, 8192
HEADER, MAX_TABLE = 16, 31


class _Bits:
    def __init__(self, data, start, end):
        self.data, self.at, self.end = data, start*8, end*8

    def take(self, count, value=0):
        """`count` more bits after those of `value`."""
        if self.at+count > self.end:
            raise EOFError
        for at in range(self.at, self.at+count):
            value = value << 1 | self.data[at >> 3] >> (7-(at & 7)) & 1
        self.at += count
        return value

    def length(self, longest):
        """An Elias gamma code: as many ones as bits follow, a zero unless that is the most there can be, the bits."""
        count = 0
        while count < longest and self.take(1):
            count += 1
        return self.take(count, 1)


def decode(image, start, *, limit=MAX_SIZE):
    """(unpacked bytes, end offset of the stream) for the stream at `start`, or None."""
    if start < 0 or image[start+2:start+4] != b'pu' or start+HEADER > len(image):
        return None
    first, last = (struct.unpack_from('<H', image, start+at)[0] for at in (0, 4))
    escape, escape_bits, longest, most, extra, listed = (image[start+at] for at in (6, 9, 10, 11, 12, 15))
    longest -= 1
    if (not 1 <= longest <= 7 or most != 1 << longest or escape_bits > 8 or escape >> escape_bits or extra > 8
            or listed > MAX_TABLE):
        return None
    body = start+HEADER+listed
    end = body+(last+0x100-first & 0xffff)
    if end > len(image):
        return None
    table, bits, out = image[start+HEADER:body], _Bits(image, body, end), bytearray()
    try:
        while len(out) <= limit:
            code = bits.take(escape_bits)
            if code != escape:
                out.append(bits.take(8-escape_bits, code))
                continue
            length = bits.length(longest)
            if length > 1:
                page = bits.length(longest)
                if page == 2*most-1:
                    # The end mark, in the last byte the header counts.
                    return (bytes(out), end) if out and bits.at+7 >> 3 == end else None
                page = bits.take(extra, page-1)
            elif not bits.take(1):
                page = 0
            elif not bits.take(1):  # A byte that begins like the escape, which then changes.
                old, escape = escape, bits.take(escape_bits)
                out.append(bits.take(8-escape_bits, old))
                continue
            else:
                length, pages = bits.length(longest), 0
                if length >= most:
                    length = bits.take(8-longest, length) & 0xff
                    pages = bits.length(longest)-1
                rank = bits.length(longest)
                if rank < 32:
                    if rank > listed:
                        return None
                    value = table[rank-1]
                else:
                    value = bits.take(3, rank) & 0xff
                out += bytes((value,))*(pages*256+length+1)
                continue
            back = page*256+(bits.take(8) ^ 0xff)+1
            if back > len(out):
                return None
            for _ in range(length+1):
                out.append(out[-back])
    except EOFError:
        pass
    return None


def find(image, *, check=lambda: None):
    """{start: (unpacked bytes, end)} for every whole stream."""
    found, total, reached = {}, 0, 0
    for match in re.finditer(b'pu', image):
        start = match.start()-2
        if start < reached:
            continue
        check()
        stream = decode(image, start, limit=min(MAX_SIZE, MAX_TOTAL-total))
        if not stream:
            continue
        found[start] = stream
        total += len(stream[0])
        reached = stream[1]
        if len(found) >= MAX_STREAMS or total >= MAX_TOTAL:
            break
    return found


def regions(image, streams, copies):
    """The streams, and the pictures they likely hold."""
    result, used = [], pictures.readers(image, streams)
    for start, (data, end) in streams.items():
        said = f'It unpacks to {len(data):,} bytes and ends exactly where its header says.'
        held = ' They read as a screen map.' if screen_maps.like(data) else ''
        result.append(dict(offset=start, size=end-start, expanded_size=len(data), kind='compressed', layout=LAYOUT,
                           confidence='validated', label=f'Pucrunch stream ({len(data):,} bytes)', reason=said+held))
        look = None if held else pictures.shape(data)
        if look:
            colours = pictures.palettes_with(used[start], copies)
            result.append(dict(pictures.region(start, end-start, look, colours, said), layout=IMAGE,
                               expanded_size=len(data)))
    return result


def preview(image, asset, selection):
    stream = decode(image, asset['offset'])
    if not stream or len(stream[0]) != asset['expanded_size']:
        raise formats.AssetError('The stream no longer unpacks. Scan ROM Explorer again.')
    return pictures.render(image, stream[0], asset, selection)
