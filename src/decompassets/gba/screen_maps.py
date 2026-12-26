"""Screen maps kept as they are: halfwords that name a tile, its flips and its palette.

Nothing marks them, but the tools that cut a picture into tiles number the tiles in the order they first appear, so
most changes from one entry to the next are to the next tile. Tables that only rise read like that too, but a map goes
back, to its blank tile above all. That is only likely, so these are `tentative`, and the code must point at them.
Their width isn't known.
"""
from __future__ import annotations

import struct
from bisect import bisect_right

from . import bios

LAYOUT = 'gba-screen-map'
LONGEST = 0x2000  # bytes: 64 by 64 entries, the largest text background
SHORTEST, TOGETHER = 32, 384  # bytes of one map, and of the maps side by side that are listed
LIKELY = 0.6  # the part of the changes that are to the next tile, at least
BREAKS = 4  # changes to a tile further back, at least: a table that only rises has none
MIRRORED = 0x400
ABOVE = 512  # bytes before a map that may belong to it, at most
NEW = 8  # tiles that must appear in order there, at least
ATTRIBUTES = 8  # kinds of flip and palette in one map, at most


def _steps(data):
    """(changes to the next tile, other changes, those of them that go back), or None with too many attributes.

    In a part drawn mirrored the next tile is the one before.
    """
    entries = struct.unpack(f'<{len(data)//2}H', data[:len(data) & ~1])
    if len({entry >> 10 for entry in entries}) > ATTRIBUTES:
        return None
    following = other = back = 0
    for before, after in zip(entries, entries[1:]):
        if before == after:
            continue
        step = (after & 0x3ff)-(before & 0x3ff)
        if step == (-1 if before & after & MIRRORED else 1):
            following += 1
        else:
            other += 1
            back += step < 0
    return following, other, back


def _follows(steps):
    return steps is not None and steps[0] >= 4 and steps[0] >= LIKELY*(steps[0]+steps[1])


def begins(image, start, floor):
    """Where a map that is known to go on at `start` begins, at `floor` at the earliest.

    Tiles are numbered as they first appear, so from a map's beginning no entry is more than one past the highest
    before it. The place from which the most entries are exactly that one is where the map begins.
    """
    floor = max(floor, start-ABOVE)
    floor += (start-floor) % 2
    entries = struct.unpack(f'<{(start-floor)//2}H', image[floor:start])
    best, most = start, NEW-1
    for first in range(len(entries)-1, -1, -1):
        highest, new = entries[first], 0
        for entry in entries[first+1:]:
            if entry > highest+1:
                break
            if entry == highest+1:
                highest, new = entry, new+1
        else:
            if new > most:  # of several such places the last: blank bytes before a map are not its own
                best, most = floor+2*first, new
    return best


def like(data):
    """Whether the bytes, all of them, read as a screen map."""
    if len(data) < TOGETHER or len(data) % 2:
        return False
    steps = _steps(data)
    return _follows(steps) and steps[2] >= BREAKS


def regions(image, taken, *, check=lambda: None):
    """The maps the image points at, outside `taken`, the (start, end) of what is already known."""
    known = []
    for start, end in sorted(taken):
        if known and start <= known[-1][1]:
            known[-1][1] = max(end, known[-1][1])
        else:
            known.append([start, end])
    starts, places = [start for start, _ in known], bios.targets(image)
    groups = []
    for number, start in enumerate(places):
        if number % 1024 == 0:
            check()
        at = bisect_right(starts, start)
        if at and known[at-1][1] > start or not _follows(_steps(image[start:start+SHORTEST])):
            continue
        # A map ends where the next thing begins, at the latest.
        end = min(places[number+1] if number+1 < len(places) else len(image),
                  starts[at] if at < len(starts) else len(image))
        if not SHORTEST <= end-start <= LONGEST or not _follows(steps := _steps(image[start:end])):
            continue
        if groups and groups[-1][1] == start:
            group = groups[-1]
            groups[-1] = (group[0], end, group[2]+1, group[3]+steps[2])
        else:
            groups.append((start, end, 1, steps[2]))
    return [dict(offset=start, size=end-start, kind='data', layout=LAYOUT, confidence='tentative',
                 label=f'Screen map{"s" if count > 1 else ""} ({(end-start)//2:,} entries, likely)',
                 reason=f'The game points at {"each of these " + str(count) + " pieces" if count > 1 else "it"}, and '
                        'most of the entries name the tile after the one before, as the maps of cut-up pictures do.')
            for start, end, count, breaks in groups if end-start >= TOGETHER and breaks >= BREAKS]
