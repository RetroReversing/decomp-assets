"""16-bit bitmaps a table of pointers lists, a fixed number of bytes apart.

Title screens, briefings and photographs kept as they are, one colour a pixel, have no header: what shows them is a
table whose addresses step by one picture's size. The width is the one at which the rows continue, and a table counts
only when most of its pictures agree on it, so the pictures are `tentative`.
"""
from __future__ import annotations

import re
import struct
from collections import Counter

from . import canvas

ROM = 0x08000000
BITMAP = 'gba-bitmap'
SIZES = (30000, 200000)  # bytes of one picture
SCREEN = 240*160*2
WIDTHS = range(64, 513)
STEPS = (4, 8, 12, 16)  # bytes between the table's pointers


def _runs(image, check):
    """(picture size, addresses) of every run of pointers, evenly spaced in memory, that step by one size."""
    words = {}
    for n, match in enumerate(re.finditer(rb'[\x08\x09]', image[3::4])):
        if n % 65536 == 0:
            check()
        at = 4*match.start()
        start = int.from_bytes(image[at:at+4], 'little')-ROM
        if 0 <= start < len(image) and not start % 4:
            words[at] = start
    found = []
    for step in STEPS:
        for at, start in words.items():
            size = words.get(at+step, -1)-start
            if not SIZES[0] <= size <= SIZES[1] or size % 2 or words.get(at-step) == start-size:
                continue
            count = 2
            while words.get(at+step*count) == start+size*count:
                count += 1
            if (count >= 4 or size == SCREEN) and start+size*count <= len(image):
                found.append((size, [start+size*n for n in range(count)]))
    return sorted(found)


def width(data):
    """The pixels a row of 16-bit bitmap `data` holds, or None when its rows don't say."""
    pixels = len(data)//2
    values = struct.unpack_from(f'<{pixels}H', data)

    def change(lag):
        total = count = 0
        for at in range(0, pixels-lag, 11):
            a, b = values[at], values[at+lag]
            total += abs((a & 31)-(b & 31))+abs((a >> 5 & 31)-(b >> 5 & 31))+abs((a >> 10 & 31)-(b >> 10 & 31))
            count += 1
        return total/max(1, count)

    widths = [w for w in WIDTHS if not pixels % w and 16 <= pixels//w <= 512]
    if not widths:
        return None
    best = min(widths, key=change)
    at = change(best)
    # A sharp dip: the neighbouring widths shear every column, and distant pixels have nothing in common.
    return best if at <= 0.87*min(change(best-1), change(best+1)) and at <= 0.5*change(pixels//3+7) else None


def regions(image, *, check=lambda: None):
    result, taken = [], []
    for size, starts in _runs(image, check):
        check()
        fresh = [s for s in starts if not any(s < end and begin < s+size for begin, end in taken)]
        if not fresh:
            continue
        found = Counter(width(image[s:s+size]) for s in fresh)
        found.pop(None, None)
        if not found:
            continue
        best, agree = found.most_common(1)[0]
        if agree*3 < len(fresh)*2:
            continue
        height = size//2//best
        for start in fresh:
            taken.append((start, start+size))
            what = 'Full-screen picture' if (best, height) == (240, 160) else f'{best} by {height} picture'
            result.append(dict(
                offset=start, size=size, kind='image', layout=BITMAP, confidence='tentative', frames=1, palettes=1,
                label=f'{what} (16-bit)', width=best,
                preview_settings=canvas.shown(start, width=best, height=height, display_format='BGR555 bitmap'),
                reason=f'One of {len(starts)} pictures a pointer table lists {size:,} bytes apart, whose rows '
                       f'continue every {best} pixels.'))
    return result


def preview(image, asset, selection):
    width = asset['width']
    height = asset['size']//2//width
    raw = image[asset['offset']:asset['offset']+width*height*2]
    pixels = b''.join(bytes(((v & 31)*255//31, (v >> 5 & 31)*255//31, (v >> 10 & 31)*255//31, 255))
                      for v, in struct.iter_unpack('<H', raw))
    return canvas.png(width, height, pixels, 'One BGR555 colour a pixel.')
