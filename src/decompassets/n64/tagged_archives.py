"""Two containers a block-puzzle game keeps nearly all of its cartridge in, each proved by where its files land.

- An offset archive: a big-endian halfword count, then that many words, offsets from the count itself. The first is
  the first member's place, right after the table (2 + 4 × count), and the last is the archive's end. A repeated
  offset is an empty slot. Every member starts with a tag and its expanded length: `H2OS` for compressed data,
  `H2ON` for data stored as it is (so its length is the member's, less the eight-byte header and a pad byte).
- A record directory: a count and a data length, then 16-byte records of (type, packed flag, stored size, expanded
  size, offset). Offsets count from the first 16-byte boundary after the table; each file starts where the one before
  ends, give or take alignment zeros, and the last one ends at the data length. A file whose flag is clear is stored
  as it is.

The compressed streams are not decoded; their extents come from the containers.
"""
from __future__ import annotations

import struct

LAYOUT = 'tagged-archive'
_TAGS = (b'H2OS', b'H2ON')
_MEMBERS = 4
_RECORDS = 8


def _row(offset, size, kind, label, confidence, reason, **extra):
    return dict(offset=offset, size=size, kind=kind, layout=LAYOUT, label=label, confidence=confidence, reason=reason,
                **extra)


def archive(image, at):
    """(offset from `at`, size, tag, expanded size) of each slot of the offset archive at `at`, or None."""
    if at+6 > len(image):
        return None
    count, first = struct.unpack_from('>HI', image, at)
    if count <= _MEMBERS or first != 2+4*count or at+first > len(image):
        return None
    offsets = struct.unpack_from(f'>{count}I', image, at+2)
    if at+offsets[-1] > len(image) or any(b < a for a, b in zip(offsets, offsets[1:])):
        return None
    slots, members = [], 0
    for offset, following in zip(offsets, offsets[1:]):
        size = following-offset
        if not size:
            slots.append((offset, 0, b'', 0))
            continue
        tag = image[at+offset:at+offset+4]
        if size < 8 or tag not in _TAGS:
            return None
        expanded = int.from_bytes(image[at+offset+4:at+offset+8], 'big')
        if tag == b'H2ON' and size-8-expanded not in (0, 1):
            return None
        slots.append((offset, size, tag, expanded))
        members += 1
    return slots if members >= _MEMBERS else None


def _archive_regions(image, check):
    end = 0
    for at in range(0, len(image)-16, 16):
        if not at % 0x100000:
            check()
        # Cheap rejection first: the first offset is the size of the table the count describes.
        if at < end or int.from_bytes(image[at+2:at+6], 'big') != 2+4*int.from_bytes(image[at:at+2], 'big'):
            continue
        if not (slots := archive(image, at)):
            continue
        count = len(slots)+1
        yield _row(at, 2+4*count, 'data', f'Archive offset table ({len(slots):,} slots)', 'validated',
                   'Its offsets rise from the end of the table and every member begins with a container tag.')
        for number, (offset, size, tag, expanded) in enumerate(slots):
            if not size:
                continue
            packed = tag == b'H2OS'
            yield _row(at+offset, size, 'compressed' if packed else 'archive file',
                       f'Archive file {number} ({"compressed, " if packed else ""}{tag.decode()})', 'validated',
                       'The archive table gives its extent and it begins with the tag.'
                       + (' The compression is not decoded.' if packed else ''),
                       expanded_size=expanded)
        end = at+slots[-1][0]+slots[-1][1]


def records(image, at):
    """(data start, records) of the record directory at `at`, or None. A record is (type, flag, stored,
    expanded, offset from the data start)."""
    if at+24 > len(image):
        return None
    count, length = struct.unpack_from('>II', image, at)
    table_end = at+8+16*count
    start = (table_end+15)//16*16
    if not _RECORDS <= count <= 0x10000 or not length or start+length > len(image):
        return None
    entries, end = [], 0
    for position in range(at+8, table_end, 16):
        kind, flag, stored, expanded, offset = struct.unpack_from('>HHIII', image, position)
        if (not 0 < kind < 64 or flag > 1 or not 0 < stored <= expanded+64 or (not flag and stored != expanded)
                or not end <= offset < end+16 or any(image[start+end:start+offset])):
            return None
        entries.append((kind, flag, stored, expanded, offset))
        end = offset+stored
    return (start, entries) if entries[0][4] == 0 and 0 <= length-end < 16 else None


def _record_regions(image, check):
    end = 0
    for at in range(0, len(image)-24, 8):
        if not at % 0x100000:
            check()
        # Cheap rejection first: the first record has a small type, a flag of 0 or 1 and offset 0.
        if at < end or image[at+8] or image[at+10] or image[at+11] > 1 or image[at+20:at+24] != bytes(4):
            continue
        if not (found := records(image, at)):
            continue
        start, entries = found
        yield _row(at, 8+16*len(entries), 'data', f'Record directory ({len(entries):,} files)', 'validated',
                   'Its files follow one another from the end of the table and fill the stated data length.')
        for number, (kind, flag, stored, expanded, offset) in enumerate(entries):
            packed = flag and stored < expanded
            yield _row(start+offset, stored, 'compressed' if packed else 'archive file',
                       f'Directory file {number} (type {kind}{", compressed" if packed else ""})', 'validated',
                       'A directory record gives its place and stored size.'
                       + (' The compression is not decoded.' if packed else ''),
                       expanded_size=expanded)
        end = start+entries[-1][4]+entries[-1][2]


def regions(image, *, check=lambda: None):
    return [*_archive_regions(image, check), *_record_regions(image, check)]
