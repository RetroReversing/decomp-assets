"""Three big-endian directory layouts an N64 brawler keeps its level data in, each proved by where its files land.

- A paired directory: the words 2 and a count, 24 zero bytes, then one (offset, expanded size, stored size) entry
  of 8 bytes per file, offsets from the header. Unused entries are zero; the first file follows the last entry and
  files never overlap.
- A contiguous directory: (offset, size) pairs from the table itself; the table ends where the first file starts and
  each file starts where the one before ends.
- Back-to-back level files: a word giving where the file's (id, offset) directory is, the data, the directory with
  rising offsets, zeros and a trailing word or two, padded to the 16-byte boundary where the next file starts.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'sized-directory'
_PAIRED = re.compile(rb'\x00\x00\x00\x02(?=.{4}\x00{24})', re.DOTALL)


def _row(offset, size, kind, label, confidence, reason):
    return dict(offset=offset, size=size, kind=kind, layout=LAYOUT, label=label, confidence=confidence, reason=reason)


def paired(image, at):
    """(offset from `at`, expanded, stored) of the used entries of the paired directory at `at`, or None."""
    count = int.from_bytes(image[at+4:at+8], 'big')
    start = 32+8*count
    if not 16 <= count <= 65535 or at+start > len(image):
        return None
    entries = [e for e in struct.iter_unpack('>IHH', image[at+32:at+start]) if any(e)]
    spans = sorted({(offset, stored) for offset, _, stored in entries})
    if len(spans) < 16 or spans[0][0] != start:
        return None
    end = start
    for offset, stored in spans:
        if not stored or offset < end or at+offset+stored > len(image):
            return None
        end = offset+stored
    return entries


def _paired_regions(image, check):
    for hit in _PAIRED.finditer(image):
        check()
        at = hit.start()
        if at % 4 or not (entries := paired(image, at)):
            continue
        yield _row(at, 32+8*int.from_bytes(image[at+4:at+8], 'big'), 'data', f'File directory ({len(entries):,} entries)',
                   'validated', 'Its count places the first file right after the table and no two files overlap.')
        spans = sorted({(offset, stored) for offset, _, stored in entries})
        for number, ((offset, stored), following) in enumerate(zip(spans, spans[1:]+[(None, 0)])):
            # Files are padded to their alignment; the padding goes with the file before it.
            if following[0] is not None and following[0]-offset-stored < 8:
                stored = following[0]-offset
            yield _row(at+offset, stored, 'archive file', f'Directory file {number}', 'tentative',
                       'A directory entry gives its place and stored size.')


def contiguous(image, at):
    """(offset from `at`, size) pairs of the contiguous directory at `at`, or None."""
    first = int.from_bytes(image[at:at+4], 'big')
    if first % 8 or not 64*8 <= first <= 65536*8 or at+first > len(image):
        return None
    entries = list(struct.iter_unpack('>II', image[at:at+first]))
    end = first
    for offset, size in entries:
        if offset != end or not size:
            return None
        end += size
    return entries if at+end <= len(image) else None


def _contiguous_regions(image, check):
    end = 0
    for at in range(0, len(image)-64*8, 16):
        if not at % 0x100000:
            check()
        # Cheap rejection first: a plausible table size, and the second file following the first.
        if at < end or image[at] or image[at+3] & 7:
            continue
        first, size, second = struct.unpack_from('>III', image, at)
        if second != first+size or not (entries := contiguous(image, at)):
            continue
        yield _row(at, first, 'data', f'File directory ({len(entries):,} entries)', 'validated',
                   'Each offset is the one before plus its size, the first file right after the table.')
        for number, (offset, length) in enumerate(entries):
            yield _row(at+offset, length, 'archive file', f'Directory file {number}', 'tentative',
                       'A directory entry gives its offset and size.')
        end = at+entries[-1][0]+entries[-1][1]


def level_file(image, at):
    """(directory offset, (id, offset) entries, end) of the level file at `at`, or None."""
    if at+16 > len(image):
        return None
    table = int.from_bytes(image[at:at+4], 'big')
    if table % 4 or not 64 <= table < 0x400000 or at+table+16 > len(image):
        return None
    entries, position, last = [], at+table, 0
    while position+8 <= len(image):
        identifier, offset = struct.unpack_from('>II', image, position)
        if not identifier and not offset:
            break
        if not last < offset < table:
            return None
        entries.append((identifier, offset))
        last = offset
        position += 8
    # One rising list read two words at a time (a table of pointers) is not a directory of ids and offsets.
    if len(entries) < 8 or all(offset < following < later for (_, offset), (following, later) in zip(entries, entries[1:])):
        return None
    # Zeros, then a last word or two, up to the file's 16-byte boundary.
    while position+4 <= len(image) and position-at-table < 0x8000:
        if image[position:position+4] != bytes(4):
            end = (position+4+15)//16*16
            return (table, entries, end) if end <= len(image) else None
        position += 4
    return None


def _level_regions(image, check):
    at = 0
    while at+64 < len(image):
        if not at % 0x100000:
            check()
        files, position = [], at
        while (found := level_file(image, position)):
            files.append((position, *found))
            position = found[2]
        if len(files) < 2:
            at += 16
            continue
        for start, table, entries, end in files:
            yield _row(start, entries[0][1], 'data', f'Level file header and data ({len(files)} files back to back)',
                       'tentative', 'The part of a level file before the first block its directory names.')
            for (identifier, offset), (_, following) in zip(entries, entries[1:]+[(0, table)]):
                yield _row(start+offset, following-offset, 'archive file', f'Level block {identifier:#x}', 'tentative',
                           "The level file's directory places a block here.")
            yield _row(start+table, end-start-table, 'data', f'Level file directory ({len(entries):,} blocks)',
                       'validated', 'Rising offsets inside the file, then zeros and a trailer before the next file.')
        at = position


def regions(image, *, check=lambda: None):
    return [*_paired_regions(image, check), *_contiguous_regions(image, check), *_level_regions(image, check)]
