"""Resources the program lists by their cartridge start and end.

Many games keep a table of (start, end) word pairs in their data and copy a resource by the pair; the pairs sit in
records of any width. Where 32 or more of them follow on from each other with no gap, each names a resource. An N64
fighting game lists ~10 MB this way and an N64 racing game ~9.5 MB, all of which showed as unknown.
"""
from __future__ import annotations

import struct

LAYOUT = 'program-extent-table'
_PROGRAM = 0x101000  # the cartridge header and the megabyte the console boots from
_MIN_CHAIN = 32
_MIN_SPAN = 0x20000
_MAX_FILE = 0x200000


def content(image, offset):
    """(kind, name) of what starts at `offset`, when its first bytes say."""
    if image[offset:offset+3] == b'\xff\xd8\xff':
        return 'image', 'JPEG image'
    if image[offset:offset+13] in (b'N64 PtrTables', b'N64 WaveTable'):
        return 'audio', 'sound bank'
    return 'data', None


def chains(image, check=lambda: None):
    """Gapless runs of extents, each a list of boundaries, from the pairs in the program."""
    size = len(image)
    words = struct.unpack_from(f'>{min(_PROGRAM, size)//4}I', image)
    pairs: dict[int, set[int]] = {}
    for index in range(0x1000//4, len(words)-1):
        if not index % 65536:
            check()
        start, end = words[index], words[index+1]
        if 0x1000 < start < end <= size and not start % 16 and not end % 16 and 32 <= end-start <= _MAX_FILE:
            pairs.setdefault(start, set()).add(end)
    found = []
    while pairs:
        check()
        # The longest path: the finest division of the bytes, not a coincidence that jumps over many files.
        best: dict[int, tuple[int, int]] = {}
        for start in sorted(pairs):
            length = best.get(start, (0, 0))[0]+1
            for end in pairs[start]:
                if best.get(end, (0, 0))[0] < length:
                    best[end] = (length, start)
        end = max(best, key=lambda boundary: best[boundary][0])
        if best[end][0] < _MIN_CHAIN:
            break
        path = [end]
        while path[-1] in best:
            path.append(best[path[-1]][1])
        path.reverse()
        low, high = path[0], path[-1]
        pairs = {start: kept for start, ends in pairs.items() if not low <= start < high
                 if (kept := {item for item in ends if item <= low or start >= high})}
        # Evenly spaced boundaries are a table of numbers, not of files.
        if high-low >= _MIN_SPAN and len({b-a for a, b in zip(path, path[1:])}) >= 8:
            found.append(path)
    return found


def regions(image, *, check=lambda: None):
    found = []
    for path in chains(image, check):
        for start, end in zip(path, path[1:]):
            kind, name = content(image, start)
            found.append(dict(offset=start, size=end-start, kind=kind, layout=LAYOUT, confidence='tentative',
                              label=f'Listed {name}' if name else 'Resource listed by the program',
                              reason=f'One of {len(path)-1:,} back-to-back extents the program lists by start and '
                                     'end.'))
    return found
