"""Little-endian directories of (offset, expanded size) entries: a count written twice, then one pair per file.

Offsets are from the directory itself, rise, and the first file follows the last pair; a file ends where the next
starts (the second word is its expanded size, not its stored one). An N64 platformer keeps 3,768
files this way; the zlib streams among them are left to the stream decoder.
"""
from __future__ import annotations

import re
import struct

LAYOUT = 'counted-directory'
_MIN, _MAX = 8, 65535
# The same count twice, little-endian, below 65536.
_HEADER = re.compile(rb'(?=(..)\x00\x00\1\x00\x00)', re.DOTALL)


def directory(image, at):
    """The (offset, expanded size) pairs of the directory at `at`, or None."""
    count = int.from_bytes(image[at:at+4], 'little')
    end = at+8+8*count
    if not _MIN <= count <= _MAX or end > len(image):
        return None
    pairs = struct.unpack_from(f'<{2*count}I', image, at+8)
    entries = list(zip(pairs[::2], pairs[1::2]))
    if entries[0][0] != 8+8*count:
        return None
    offsets = [offset for offset, _ in entries]
    if any(b < a for a, b in zip(offsets, offsets[1:])) or at+offsets[-1] > len(image):
        return None
    return entries


def regions(image, *, check=lambda: None):
    found, end = [], 0
    for index, hit in enumerate(_HEADER.finditer(image)):
        if not index % 4096:
            check()
        at = hit.start()
        if at % 4 or at < end or not (entries := directory(image, at)):
            continue
        found.append(dict(offset=at, size=8+8*len(entries), kind='data', layout=LAYOUT,
                          label=f'File directory ({len(entries):,} entries)', confidence='validated',
                          reason='A count written twice, then rising offsets and expanded sizes, the first file right after.'))
        for number, ((offset, _), (following, _)) in enumerate(zip(entries, entries[1:])):
            start, size = at+offset, following-offset
            # zlib streams are measured and validated by the stream decoder.
            if size and not (image[start:start+1] == b'x' and int.from_bytes(image[start:start+2], 'big') % 31 == 0):
                found.append(dict(offset=start, size=size, kind='data', layout=LAYOUT, label=f'Directory file {number}',
                                  confidence='tentative', reason='A directory entry places a file here.'))
        end = at+entries[-1][0]
    return found
