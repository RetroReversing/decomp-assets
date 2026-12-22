"""Containers of files named in a string table, listed by 16-byte records.

The header's second word points from the header to an index, whose first word points from the header to the records:
(name offset, data offset, size, 0). Name offsets count from the header and the data offsets from four bytes past it;
the names follow the last record. An N64 adventure game keeps ~3,800 voice and text files this way, and the small
tables between its compressed streams showed as thousands of bytes of unknown data.
"""
from __future__ import annotations

import struct

LAYOUT = 'named-directory'
_MIN, _MAX = 16, 65535


def directory(image, at):
    """(index offset, records offset, records) of the container at `at`, or None."""
    size = len(image)
    index = int.from_bytes(image[at+4:at+8], 'big')
    if index < 32 or index % 4 or at+index+4 > size:
        return None
    start = int.from_bytes(image[at+index:at+index+4], 'big')
    if start <= index or start % 4 or at+start+16 > size:
        return None
    name, data, _, zero = struct.unpack_from('>4I', image, at+start)
    # The names follow the records, so the first record's name is past them all.
    if zero or name < start+16*_MIN or name >= start+17*_MAX or data >= len(image):
        return None
    records, low, position = [], name, start
    while position < low:
        if at+position+16 > size:
            return None
        record = struct.unpack_from('>4I', image, at+position)
        name, data, _, zero = record
        if zero or at+data >= size or name < position+16 or at+name >= size or image[at+name-1]:
            # A name starts after a NUL; the first one follows the last record's zero word.
            return None
        records.append(record)
        low = min(low, name)
        position += 16
    if position != low or not _MIN <= len(records) <= _MAX:
        return None
    return index, start, records


def regions(image, *, check=lambda: None):
    found, end = [], 0
    words = struct.unpack_from(f'>{len(image)//4}I', image)
    for i in range(len(words)-4):
        if not i % 65536:
            check()
        # The header's index offset, then two zero words.
        if not words[i+1] or words[i+2] or words[i+3] or i*4 < end:
            continue
        at = i*4
        entries = directory(image, at)
        if not entries:
            continue
        index, start, records = entries
        stop = image.find(b'\0', at+max(record[0] for record in records))
        if stop < 0:
            continue
        stop += 1
        found.append(dict(offset=at+index, size=stop-at-index, kind='data', layout=LAYOUT,
                          label=f'File directory ({len(records):,} named files)', confidence='validated',
                          reason='Records of name, place and size, every name starting a string in the table after '
                                 'them.'))
        # Some records point past the index, into data this container does not hold.
        offsets = sorted({record[1] for record in records if record[1] < index-4} | {index-4})
        names = {record[1]: record[0] for record in records}
        for offset, following in zip(offsets, offsets[1:]):
            begin = at+4+offset
            # Compressed streams are measured and checked by the stream decoder.
            if following <= offset or image[begin:begin+4] in (b'Yay0', b'Yaz0', b'MIO0'):
                continue
            name = image[at+names[offset]:at+names[offset]+40].split(b'\0')[0].decode('ascii', 'replace')
            found.append(dict(offset=begin, size=following-offset, kind='data', layout=LAYOUT,
                              label=f'File {name}', confidence='tentative',
                              reason='A named directory record places a file here.'))
        end = stop
    return found
