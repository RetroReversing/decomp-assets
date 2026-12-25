"""Stages drawn from blocks of 2 by 2 tiles, two scrolling layers each.

A stage is a record of ten words and a pair of halfwords: its two maps, its tile attributes, its width and height in
tiles, the tiles of each layer, zero, its 256 colours and the blocks of each layer. A map has a halfword for each
block of the stage; a block is four screen entries (a tile, its flips and its palette bank). The 4bpp tiles are run lengths
whose size has its bytes from high to low (bios.py). The attributes are a byte a tile, for the game's rules.

A record is accepted only when both layers hold together: tiles that unpack to their size, blocks that name tiles
they have, a map whose every cell names a block, and nothing past the image.
"""
from __future__ import annotations

import re
import struct

from .. import formats
from . import bios, canvas, loads

RECORD, LAYER, PALETTE = 'gba-stage-record', 'gba-stage-layer', 'gba-stage-palette'
BLOCKS, MAP, ATTRIBUTES = 'gba-stage-blocks', 'gba-stage-map', 'gba-stage-attributes'
SIZE = 44
MAX_SIDE, MAX_STAGES, MAX_TILES = 1024, 512, 1024*32
VIEW = 1024  # pixels across a full-size section
# The high bytes of the record's words: pointers but for the two sizes and the zero.
POINTERS = re.compile(rb'(?=[\x08\x09]{3}.[\x08\x09]{2}\0[\x08\x09]{3})', re.S)


def _layer(image, map_at, blocks_at, tiles_at, across, down, ends):
    """dict(map, blocks, tiles, spans) of one layer, or None. `ends` are the starts of the stage's other parts."""
    cells = across*down
    if map_at % 2 or blocks_at % 2 or map_at+cells*2 > len(image):
        return None
    numbers = struct.unpack_from(f'<{cells}H', image, map_at)
    count = max(numbers)+1
    packed = bios.run_lengths(image, tiles_at, MAX_TILES, order='big')
    if not packed or len(packed[0]) % 32 or blocks_at+count*8 > len(image):
        return None
    tiles, tiles_end = packed
    entries = struct.unpack_from(f'<{count*4}H', image, blocks_at)
    if max(entry & 0x3ff for entry in entries)*32 >= len(tiles) or not any(numbers) and not any(tiles):
        return None
    spans = dict(map=(map_at, map_at+cells*2), blocks=(blocks_at, blocks_at+count*8), tiles=(tiles_at, tiles_end))
    # Blocks no cell uses are still the stage's: the list runs to the next part, when that is close and whole.
    after = min((end for end in ends if end >= blocks_at+count*8), default=None)
    if after is not None and after-blocks_at-count*8 <= 512*8 and (after-blocks_at) % 8 == 0:
        spans['blocks'] = (blocks_at, after)
    return dict(map=numbers, entries=entries, tiles=tiles, spans=spans)


def read(image, at):
    """The stage whose record is at `at`, or None."""
    if at < 0 or at+SIZE > len(image):
        return None
    words = struct.unpack_from('<3I2H6I', image, at)
    map0, map1, attributes, width, height, tiles0, tiles1, zero, palette, blocks0, blocks1 = (
        *(w-loads.ROM for w in words[:3]), *words[3:5], *(w-loads.ROM for w in words[5:7]), words[7],
        *(w-loads.ROM for w in words[8:]))
    if (zero or width % 2 or height % 2 or not 16 <= width <= MAX_SIDE or not 16 <= height <= MAX_SIDE
            or palette % 2 or palette+512 > len(image) or attributes+width*height > len(image)):
        return None
    starts = (map0, map1, attributes, tiles0, tiles1, palette, blocks0, blocks1)
    layers = []
    for parts in ((map0, blocks0, tiles0), (map1, blocks1, tiles1)):
        layer = _layer(image, *parts, width//2, height//2, starts)
        if not layer:
            return None
        layers.append(layer)
    return dict(width=width, height=height, palette=palette, attributes=attributes, layers=layers)


def find(image, *, check=lambda: None):
    """[(offset, stage)] of every record."""
    found = []
    for match in POINTERS.finditer(image[3::4]):
        at = 4*match.start()
        if struct.unpack_from('<I', image, at+24)[0]:
            continue
        check()
        if stage := read(image, at):
            found.append((at, stage))
            if len(found) >= MAX_STAGES:
                break
    return found


def _step(width, height):
    """Of how many pixels the view of a whole layer keeps one."""
    step = 1
    while (-(-width//step))*(-(-height//step)) > formats.MAX_PIXELS:
        step += 1
    return step


def _sections(width, height):
    """How many views a layer has: all of it, then full-size sections when that had to be made smaller."""
    return 1 if _step(width, height) == 1 else 1+-(-width//VIEW)*-(-height//VIEW)


def regions(image, *, check=lambda: None):
    result, seen = [], set()

    def add(span, path, **fields):
        # Stages may share parts; the first to use one names it.
        if span[0] not in seen:
            seen.add(span[0])
            result.append(dict(fields, offset=span[0], size=span[1]-span[0], archive_path=path, confidence='validated'))

    for number, (at, stage) in enumerate(find(image, check=check)):
        check()
        width, height = stage['width']*8, stage['height']*8
        name, path = f'Stage {number}', f'stage {number}'
        add((at, at+SIZE), path, kind='container', layout=RECORD, label=f'{name} ({width:,} by {height:,} pixels)',
            reason='Every cell of both its maps names a block, and every block tiles that unpack to their size.')
        palette = stage['palette']
        add((palette, palette+512), f'{path}/palette', kind='palette', layout=PALETTE, colours=[palette], frames=1,
            palettes=1, label=f'{name}, palette (256 colours)',
            preview_settings=canvas.shown(palette, width=128, height=128, display_format='BGR555 palette'),
            reason='The stage record names it.')
        attributes = stage['attributes']
        add((attributes, attributes+stage['width']*stage['height']), f'{path}/attributes', kind='collision',
            layout=ATTRIBUTES, label=f"{name}, tile attributes ({stage['width']} by {stage['height']})",
            reason='The stage record names it: a byte for each tile of the stage.')
        step = _step(width, height)
        for n, layer in enumerate(stage['layers']):
            title = f'{name}, layer {n}'
            spans = layer['spans']
            add(spans['tiles'], f'{path}/layer {n} tiles', kind='image', layout=LAYER, stage=at, layer=n, palettes=1,
                label=f"{title} ({len(layer['tiles'])//32:,} tiles, {width:,} by {height:,} pixels)",
                frames=_sections(width, height)+1,
                preview_settings=canvas.shown(spans['tiles'][0], width=-(-width//step), height=-(-height//step),
                                              display_format='4bpp BGR555'),
                reason='The stage record names its tiles, blocks, map and colours. The last frame is the tiles alone.')
            count = (spans['blocks'][1]-spans['blocks'][0])//8
            add(spans['blocks'], f'{path}/layer {n} blocks', kind='data', layout=BLOCKS,
                label=f'{title} blocks ({count:,} of 2 by 2 tiles)',
                reason='Each is four screen entries that name tiles the layer has.')
            add(spans['map'], f'{path}/layer {n} map', kind='data', layout=MAP,
                label=f"{title} map ({stage['width']//2} by {stage['height']//2} blocks)",
                reason='One block number for every cell of the stage, all in bounds.')
    return result


def _draw(stage, layer, palette, box, step):
    """RGBA lines of the tiles in `box` (left, top, right, bottom), keeping one pixel in `step` each way."""
    left, top, right, bottom = box
    across, drawn, lines = stage['width']//2, {}, []
    for y in range(top, bottom):
        cells = []
        for x in range(left, right):
            entry = layer['entries'][layer['map'][y//2*across+x//2]*4+y % 2*2+x % 2]
            if entry not in drawn:
                bank = entry >> 12
                drawn[entry] = canvas.tile(layer['tiles'], entry & 0x3ff, palette[bank*16:bank*16+16], entry & 0x400,
                                           entry & 0x800)
            cells.append(drawn[entry])
        for line in range(8):
            if ((y-top)*8+line) % step == 0:
                whole = b''.join([cell[line] for cell in cells])
                lines.append(whole if step == 1 else memoryview(whole).cast('I')[::step].tobytes())
    return lines


def _common_bank(layer):
    """The palette bank most of the layer's blocks use, for a sheet of its tiles."""
    banks = [entry >> 12 for entry in layer['entries']]
    return max(set(banks), key=banks.count)


def preview(image, asset, selection):
    if asset['layout'] == PALETTE:
        colours = canvas.colours(image[asset['offset']:asset['offset']+512])
        return canvas.png(128, 128, b''.join(b''.join(c*8 for c in colours[y*16:y*16+16])*8 for y in range(16)),
                          '16 palettes of 16 BGR555 colours, one a row. The first colour of each is transparent.')
    stage = read(image, asset['stage'])
    if not stage:
        raise formats.AssetError('The stage changed. Scan ROM Explorer again.')
    layer = stage['layers'][asset['layer']]
    colours = canvas.colours(image[stage['palette']:stage['palette']+512])
    width, height = stage['width']*8, stage['height']*8
    views = _sections(width, height)
    view = canvas.choice(selection, 'frame', views+1)
    if view == views:
        bank = _common_bank(layer)
        columns, rows = canvas.sheet(len(layer['tiles'])//32)
        lines = canvas.tiles(layer['tiles'], 4, colours[bank*16:bank*16+16], columns, rows)
        note = f'Its tiles in stored order, all in palette {bank}; the map gives each its own.'
    elif view:
        row, column = divmod(view-1, -(-width//VIEW))
        side = VIEW//8
        box = (column*side, row*side, min((column+1)*side, stage['width']), min((row+1)*side, stage['height']))
        lines = _draw(stage, layer, colours, box, 1)
        note = f'Full-size section {view} of {views-1}, from {box[0]*8:,}, {box[1]*8:,}.'
    else:
        step = _step(width, height)
        lines = _draw(stage, layer, colours, (0, 0, stage['width'], stage['height']), step)
        note = 'The whole layer.' if step == 1 else (f'The whole layer at 1/{step} of its size. '
                                                     'Choose another frame for a full-size section.')
    return canvas.png(len(lines[0])//4, len(lines), b''.join(lines), note)
