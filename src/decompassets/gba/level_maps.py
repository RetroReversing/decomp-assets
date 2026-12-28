"""Scrolling layers kept as one block: a header, its 4bpp tiles, then a map as wide and high as the layer.

Six words and a pair of halfwords open it: the block's size; 0x20, where the tiles start; where the last tile starts;
where the tiles end and the map does; the map's size; a small count; and after one more word the width and height in
cells. The map is a screen entry a cell (a tile, its flips and its palette bank), row by row over the whole layer.
Blocks follow each other, often after the 256 colours their maps use.

A block is accepted only when it holds together: the last tile 32 bytes before the map, the map two bytes a cell and
ending the block, and every cell naming a tile the block has.
"""
from __future__ import annotations

import bisect
import struct

from .. import formats
from . import canvas, loads

MAP, PALETTE = 'gba-map-block', 'gba-map-block-palette'
HEADER = 32
MAX_SIDE = 2048
VIEW = 1024  # pixels across a full-size section


def read(image, at):
    """dict(size, tiles, map, width, height) of the block at `at` (offsets within it), or None."""
    if at < 0 or at % 4 or at+HEADER > len(image):
        return None
    size, header, last, cells_at, length, count, _, width, height = struct.unpack_from('<7I2H', image, at)
    if (header != HEADER or cells_at != last+32 or not HEADER <= last < size or (cells_at-HEADER) % 32
            or not 1 <= count <= 64 or not 1 <= width <= MAX_SIDE or not 1 <= height <= MAX_SIDE
            or length != width*height*2 or size != cells_at+length or at+size > len(image)):
        return None
    tiles = (cells_at-HEADER)//32
    if max(entry & 0x3ff for entry in struct.unpack_from(f'<{width*height}H', image, at+cells_at)) >= tiles:
        return None
    return dict(size=size, tiles=tiles, map=cells_at, width=width, height=height)


def find(image, *, check=lambda: None):
    """[(offset, block)] of every block."""
    found, end, number = [], 0, 0
    at = image.find(b'\x20\0\0\0', 4)
    while at >= 0:
        number += 1
        if number % 4096 == 0:
            check()
        if at % 4 == 0 and at-4 >= end and (block := read(image, at-4)):
            found.append((at-4, block))
            end = at-4+block['size']
        at = image.find(b'\x20\0\0\0', at+1)
    return found


def palettes(image):
    """Offsets of the 256-colour palettes the cartridge's words name: a word points at one and another at the byte
    after it, and its halfwords are all colours, many of them different."""
    words = struct.unpack_from(f'<{len(image)//4}I', image)
    named = {word-loads.ROM for word in words if loads.ROM <= word < loads.ROM+len(image)}
    found = []
    for at in sorted(named):
        if at % 4 or at+0x200 not in named or found and at < found[-1]+0x200:
            continue
        colours = struct.unpack_from('<256H', image, at)
        if max(colours) < 0x8000 and len(set(colours)) >= 16:
            found.append(at)
    return found


def _before(colours, at):
    """The palette stored nearest before `at`."""
    n = bisect.bisect_right(colours, at-0x200)
    return colours[n-1] if n else None


def _step(width, height):
    """Of how many pixels the view of a whole layer keeps one."""
    step = 1
    while ((-(-width//step))*(-(-height//step)) > formats.MAX_PIXELS
           or max(width, height) > formats.MAX_DIMENSION*step):
        step += 1
    return step


def _sections(width, height):
    """How many views a layer has: all of it, then full-size sections when that had to be made smaller."""
    return 1 if _step(width, height) == 1 else 1+-(-width//VIEW)*-(-height//VIEW)


def regions(image, blocks=None, *, colours=None, check=lambda: None):
    """Every block (`blocks`, from `find`), and the palettes its maps are drawn in (`colours`, from `palettes`)."""
    blocks = find(image, check=check) if blocks is None else blocks
    if not blocks:
        return []
    colours = palettes(image) if colours is None else colours
    result, used = [], set()
    for number, (at, block) in enumerate(blocks):
        width, height = block['width']*8, block['height']*8
        palette = _before(colours, at)
        step = _step(width, height)
        used.add(palette)
        result.append(dict(
            offset=at, size=block['size'], kind='image', layout=MAP, confidence='validated', palettes=1,
            colours=[] if palette is None else [palette], frames=_sections(width, height)+1,
            label=f"Level layer {number} ({width:,} by {height:,} pixels, {block['tiles']:,} tiles)",
            preview_settings=canvas.shown(at, width=-(-width//step), height=-(-height//step),
                                          display_format='4bpp BGR555'),
            reason='Its map is two bytes a cell, ends the block, and names only tiles the block holds. '
                   'The last frame is the tiles alone.'))
    for palette in sorted(used-{None}):
        result.append(dict(
            offset=palette, size=512, kind='palette', layout=PALETTE, confidence='tentative', colours=[palette],
            frames=1, palettes=1, label='Level palette (256 colours)',
            preview_settings=canvas.shown(palette, width=128, height=128, display_format='BGR555 palette'),
            reason='Words name it and the byte after it, and it is stored before level layers.'))
    return result


def _draw(cells, tiles, colours, across, box, step):
    """RGBA lines of the cells in `box` (left, top, right, bottom), keeping one pixel in `step` each way."""
    left, top, right, bottom = box
    drawn, lines = {}, []
    for y in range(top, bottom):
        wanted = [line for line in range(8) if ((y-top)*8+line) % step == 0]
        if not wanted:
            continue
        row = []
        for entry in cells[y*across+left:y*across+right]:
            if entry not in drawn:
                bank = entry >> 12
                drawn[entry] = canvas.tile(tiles, entry & 0x3ff, colours[bank*16:bank*16+16], entry & 0x400,
                                           entry & 0x800)
            row.append(drawn[entry])
        for line in wanted:
            whole = b''.join([cell[line] for cell in row])
            lines.append(whole if step == 1 else memoryview(whole).cast('I')[::step].tobytes())
    return lines


def preview(image, asset, selection):
    at = asset['offset']
    if asset['layout'] == PALETTE:
        colours = canvas.colours(image[at:at+512])
        return canvas.png(128, 128, b''.join(b''.join(c*8 for c in colours[y*16:y*16+16])*8 for y in range(16)),
                          '16 palettes of 16 BGR555 colours, one a row. The first colour of each is transparent.')
    block = read(image, at)
    if not block:
        raise formats.AssetError('The level layer changed. Scan ROM Explorer again.')
    tiles = image[at+HEADER:at+block['map']]
    cells = struct.unpack_from(f"<{block['width']*block['height']}H", image, at+block['map'])
    if asset.get('colours'):
        palette = asset['colours'][0]
        colours = canvas.colours(image[palette:palette+512])
        note = f'Colours from {palette:#x}, the palette stored before it. '
    else:
        colours = canvas.greys(16)*16
        note = 'Nothing says which palette it uses, so the pixels are shown as greys. '
    width, height = block['width']*8, block['height']*8
    views = _sections(width, height)
    view = canvas.choice(selection, 'frame', views+1)
    if view == views:
        columns, rows = canvas.sheet(block['tiles'])
        banks = [entry >> 12 for entry in cells]
        bank = max(set(banks), key=banks.count)
        lines = canvas.tiles(tiles, 4, colours[bank*16:bank*16+16], columns, rows)
        note += f'Its tiles in stored order, all in palette {bank}.'
    elif view:
        row, column = divmod(view-1, -(-width//VIEW))
        side = VIEW//8
        box = (column*side, row*side, min((column+1)*side, block['width']), min((row+1)*side, block['height']))
        lines = _draw(cells, tiles, colours, block['width'], box, 1)
        note += f'Full-size section {view} of {views-1}, from {box[0]*8:,}, {box[1]*8:,}.'
    else:
        step = _step(width, height)
        lines = _draw(cells, tiles, colours, block['width'], (0, 0, block['width'], block['height']), step)
        note += 'The whole layer.' if step == 1 else (f'The whole layer at 1/{step} of its size. '
                                                      'Choose another frame for a full-size section.')
    return canvas.png(len(lines[0])//4, len(lines), b''.join(lines), note)
