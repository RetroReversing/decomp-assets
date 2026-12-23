"""Big-endian resource tables counted from themselves: nested count+1 offsets, or a count of (offset, size) pairs.

The first offset is the table's own size rounded up to 8, so member extents are exact, and a member laid out the
same way is a table of its own. N64 sports and shooter games on one engine keep a whole cartridge of textures,
models and sounds this way, a few thousand tables deep; others use one table for their speech or level files.
A court sports game instead writes a count and an (offset, size) pair per file, each file where the last one ended.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'counted-offset-tree'
_ROOT_ENTRIES, _ROOT_BYTES = 8, 0x1000
_MAX_ENTRIES, _MAX_NODES = 65535, 500_000
# A count below 65536, then a first offset whose low three bits are clear.
_HEADER = re.compile(rb'(?=\x00\x00..\x00[\x00-\x07]..)', re.DOTALL)


def table(image, at, limit):
    """The count+1 offsets of the table at `at` that ends by `limit`, or None."""
    if at+12 > limit:
        return None
    count = int.from_bytes(image[at:at+4], 'big')
    header = 8+4*count
    if not 1 <= count <= _MAX_ENTRIES or at+header > limit:
        return None
    if int.from_bytes(image[at+4:at+8], 'big') != (header+7) & ~7:
        return None
    offsets = struct.unpack_from(f'>{count+1}I', image, at+4)
    if at+offsets[-1] > limit or offsets[-1] <= offsets[0]:
        return None
    if any(b < a for a, b in zip(offsets, offsets[1:])):
        return None
    return offsets


def _walk(image, root, offsets, check):
    pending, seen = [(root, offsets, f'{root:#x}')], 0
    while pending:
        at, offsets, path = pending.pop()
        count = len(offsets)-1
        yield dict(offset=at, size=(8+4*count+7) & ~7, kind='data', layout=LAYOUT,
                   label=f'Resource table ({count:,} entries)', confidence='validated',
                   reason='A count, then rising offsets from here: the first is the table\'s own size, the last its end.')
        for number, (start, end) in enumerate(zip(offsets, offsets[1:])):
            seen += 1
            if seen > _MAX_NODES:
                return
            if not seen % 4096:
                check()
            if start == end:
                continue
            child = table(image, at+start, at+end)
            # A child table fills its member, but for alignment.
            if child and end-start-child[-1] < 8:
                pending.append((at+start, child, f'{path}/{number}'))
            else:
                yield dict(offset=at+start, size=end-start, kind='archive file', layout=LAYOUT,
                           archive_path=f'{path}/{number}', label=f'Resource table file {path}/{number}',
                           confidence='tentative', reason='A resource table entry gives this file\'s extent.')


def pairs(image, at):
    """The (offset, size) pairs of the contiguous table at `at`, or None."""
    count = int.from_bytes(image[at:at+4], 'big')
    header = 4+8*count
    if (not _ROOT_ENTRIES//2 <= count <= _MAX_ENTRIES or at+header > len(image)
            or int.from_bytes(image[at+4:at+8], 'big') != header):
        return None
    words = struct.unpack_from(f'>{2*count}I', image, at+4)
    entries = list(zip(words[::2], words[1::2]))
    if entries[0][0] != header:
        return None
    if any(not size or a+size != b for (a, size), (b, _) in zip(entries, entries[1:])):
        return None
    offset, size = entries[-1]
    return entries if size and _ROOT_BYTES <= offset+size <= len(image)-at else None


def _files(at, entries):
    root = f'{at:#x}'
    yield dict(offset=at, size=4+8*len(entries), kind='data', layout=LAYOUT, confidence='validated',
               label=f'Resource table ({len(entries):,} entries)',
               reason='A count, then offsets and sizes from here: each file starts where the one before it ends.')
    for number, (offset, size) in enumerate(entries):
        yield dict(offset=at+offset, size=size, kind='archive file', layout=LAYOUT, confidence='tentative',
                   archive_path=f'{root}/{number}', label=f'Resource table file {root}/{number}',
                   reason='A resource table entry gives this file\'s offset and size.')


def regions(image, *, check=lambda: None):
    found, end = [], 0
    for index, hit in enumerate(_HEADER.finditer(image)):
        if not index % 4096:
            check()
        at = hit.start()
        if at % 4 or at < end:
            continue
        if entries := pairs(image, at):
            found += _files(at, entries)
            end = at+sum(entries[-1])
            continue
        if int.from_bytes(image[at:at+4], 'big') < _ROOT_ENTRIES:
            continue
        offsets = table(image, at, len(image))
        if offsets and offsets[-1] >= _ROOT_BYTES:
            found += _walk(image, at, offsets, check)
            end = at+offsets[-1]
    return found
