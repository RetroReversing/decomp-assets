"""Pictures with nothing written down about their shape: unpacked streams, and what the code copies as it is.

The code that loads them may say where they go (loads.py) and which colours go with them; the pixels say the rest. The
edges in a picture mostly go on from one row to the next, so the distance at which they repeat tells a bitmap's width,
or a tile's depth (4 bytes a row for 16 colours, 8 for 256). In the same way the last row of a tile continues in the
tile below, which gives the width of a sheet. That is only likely, so these pictures are `tentative`.
"""
from __future__ import annotations

import re
from collections import Counter

from .. import formats
from . import canvas, loads

TILES, PALETTE, COPIED = 'gba-copied-picture', 'gba-copied-palette', 'gba-copied-data'
SAMPLE = 1 << 14
LIKELY, LOADED = 0.08, 0.03  # the part of a picture's edges that go on from the row above, at least
WIDTHS = (240, 128, 64, 32)
SHEETS = (2, 4, 8, 16, 30)
SQUARES = {4: 2, 16: 4, 64: 8}  # tiles of the hardware's square sprites, and how many are across
TALL = 64  # rows of tiles in a sheet, at most


def _continues(data, distance):
    """The part of the edges along a row (bytes that differ from the one before) that are there `distance` before too.

    Flat areas repeat at any distance, so only edges tell one from another.
    """
    sample = data[:SAMPLE]
    edges = [at for at in range(distance+1, len(sample)) if sample[at] != sample[at-1]]
    if len(edges) < 32:
        return 0
    return sum(sample[at] == sample[at-distance] and sample[at-1] == sample[at-distance-1] for at in edges)/len(edges)


def _columns(data, depth):
    """How many tiles across the sheet continues best from one row of tiles to the next."""
    size, count = depth*8, min(len(data)//(depth*8), 1024)
    best, most = SQUARES.get(count, min(count, canvas.SHEET)), 0.05
    lasts, firsts = ([data[n*size+at:n*size+at+depth] for n in range(count)] for at in (size-depth, 0))
    for columns in SHEETS:
        if len(data)//size % columns or count < columns*2 or count > columns*TALL:
            continue
        edges = [firsts[n+columns][x-1:x+1] == lasts[n][x-1:x+1] for n in range(count-columns)
                 for x in range(1, depth) if lasts[n][x] != lasts[n][x-1]]
        score = sum(edges)/len(edges) if len(edges) >= 16 else 0
        if score > most*1.1:
            best, most = columns, score
    return best


def _halfwords(data):
    """Whether the bytes are pairs, a screen map's entries or colours: low and high bytes are then of two kinds."""
    sample = data[:SAMPLE]
    low, high = Counter(sample[::2]), Counter(sample[1::2])
    return sum(abs(low[value]-high[value]) for value in low | high) > len(sample)*0.6


def shape(data, *, loaded=False):
    """dict(width, height, depth, tiled, what) that the bytes read as, or None when they don't look like a picture.

    `loaded` when the code copies them into video memory: less is asked of them then.
    """
    size = len(data)
    if size < 64 or size % 32 or len(set(data[:SAMPLE])) < 3 or _halfwords(data):
        return None
    looks = [(_continues(data, 4), 4, 0)]
    if size % 64 == 0:
        looks.append((_continues(data, 8), 8, 0))
        looks += [(_continues(data, width), 8, width) for width in WIDTHS
                  if size % width == 0 and width//16 <= size//width <= 256 and size//width >= 8]
    score, depth, width = max(looks)
    if score < (LOADED if loaded else LIKELY):
        return None
    if width:
        height = size//width
        name = 'full-screen picture' if (width, height) == (240, 160) else f'{width} by {height} picture'
        return dict(width=width, height=height, depth=8, tiled=False, what=name)
    count = size//(depth*8)
    columns = _columns(data, depth)
    rows = min(-(-count//columns), formats.MAX_PIXELS//(columns*64))
    return dict(width=columns*8, height=rows*8, depth=depth, tiled=True, what=f'{count:,} {depth}bpp tiles')


def readers(image, starts):
    """{start: offsets of the words that point at it} for each of `starts`."""
    found = {start: [] for start in starts}
    for match in re.finditer(rb'[\x08\x09]', image[3::4]):
        at = 4*match.start()
        listed = found.get(int.from_bytes(image[at:at+4], 'little')-loads.ROM)
        if listed is not None and len(listed) < 64:
            listed.append(at)
    return found


def palettes_with(used, copies, target=None):
    """Offsets of the colours loaded by the functions that read an address at `used`, the nearest first."""
    wanted = target is not None and target >= loads.OBJ_TILES
    found = []
    for copy in copies:
        if not loads.PALETTE <= copy['target'] < loads.PALETTE_END:
            continue
        for at in used:
            if 0 <= at-copy['function'] < loads.REACH:
                other = copy['target'] >= loads.OBJ_PALETTE
                found.append((other != wanted, (copy['size'] or 512) < 512, at-copy['function'], copy['source']))
    return list(dict.fromkeys(source for *_, source in sorted(found)))[:16]


def region(start, size, look, colours, reason):
    """The picture in image[start:start+size]."""
    return dict(offset=start, size=size, kind='image', confidence='tentative', frames=1, look=look,
                label=look['what'][0].upper()+look['what'][1:], palettes=max(1, len(colours)), colours=colours,
                preview_settings=canvas.shown(start, width=look['width'], height=look['height'],
                                              display_format=f"{look['depth']}bpp"),
                reason=f'{reason} Its edges line up as {look["what"]}.')


def regions(image, copies, *, check=lambda: None):
    """The colours, tiles and other data that the code copies as they are into palette and video memory."""
    result, seen = [], set()
    used = readers(image, {c['source'] for c in copies})
    # The longest copy of a place says the most about it.
    for copy in sorted(copies, key=lambda c: (c['source'], -(c['size'] or 0))):
        start, size, target = copy['source'], copy['size'], copy['target']
        if not size or start in seen or size < 32:
            continue
        check()
        seen.add(start)
        reason = f"The code at {copy['function']:#x} copies exactly {size:,} bytes to {target:#010x} ({copy['how']})."
        if target < loads.PALETTE_END:
            if start % 2 or size % 32 or target+size > loads.PALETTE_END:
                continue
            what = 'Sprite' if target >= loads.OBJ_PALETTE else 'Background' if size <= 512 else 'Whole'
            bank = target % 0x200//32
            result.append(dict(
                offset=start, size=size, kind='palette', layout=PALETTE, confidence='validated', frames=1, palettes=1,
                label=f'{what} palette ({size//2} colours'+(f', from bank {bank})' if bank else ')'), reason=reason,
                preview_settings=canvas.shown(start, width=128, height=size//32*8, display_format='BGR555 palette')))
            continue
        look = shape(image[start:start+size], loaded=True) if size <= formats.MAX_PIXELS//2 else None
        if look:
            colours = palettes_with(used[start], copies, target)
            result.append(dict(region(start, size, look, colours, reason), layout=TILES))
        else:
            result.append(dict(offset=start, size=size, kind='data', layout=COPIED, confidence='tentative',
                               label=f'Copied to video memory ({size:,} bytes, likely a screen map or plain tiles)',
                               reason=reason))
    return result


def render(image, data, asset, selection):
    """The PNG of `data`, drawn as the asset's `look` says."""
    look = asset['look']
    colours, note = canvas.chosen(image, asset, selection, 1 << look['depth'], opaque=not look['tiled'])
    width, height = look['width'], look['height']
    if look['tiled']:
        lines = canvas.tiles(data, look['depth'], colours, width//8, height//8)
    else:
        lines = [b''.join([colours[c] for c in data[y:y+width]]) for y in range(0, width*height, width)]
    return canvas.png(width, height, b''.join(lines), note)


def preview(image, asset, selection):
    data = image[asset['offset']:asset['offset']+asset['size']]
    if asset['layout'] == PALETTE:
        colours = canvas.colours(data)
        return canvas.png(128, len(data)//32*8, b''.join(b''.join(c*8 for c in colours[y:y+16])*8
                                                         for y in range(0, len(colours), 16)),
                          'One palette of 16 BGR555 colours a row. The first colour of each is transparent.')
    return render(image, data, asset, selection)
