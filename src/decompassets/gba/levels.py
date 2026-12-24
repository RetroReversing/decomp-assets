"""Level packs, the archive file that holds every stage's scrolling layers and objects.

The header is a level count, the word 0x00010001 and the offset of the entity names, then an offset per level. The
names are a zero-ended list of halfwords, from the list's own start, and the strings they lead to.

A level is 0x28 bytes and 0x28 for each layer. Its first byte counts the layers and its second numbers the layer its
overlay covers (0xff: none); words give the overlay's block map (one byte a block) and cells (16 bytes a block), the
objects' buckets and records, two short lists and the 256-colour palette.

A layer gives where in video memory it goes, its scroll speeds, which of the level's 16 palettes each of its own 16 is,
its width and height in blocks of 32 pixels, and the offsets of its tiles (4bpp), its map (a block number a cell, the
top two bits its flips) and its blocks (16 screen entries). Any block may be an `LZW.` stream or plain bytes after
their size.

A level is accepted only when every layer's map has exactly its width times its height cells, every cell names a block
it has, and every block tiles it has.
"""
import struct

from .. import formats
from . import canvas

HEADER, NAMES, LEVEL = 'gba-level-pack', 'gba-entity-names', 'gba-level'
LAYER, BLOCKS, MAP = 'gba-level-layer', 'gba-level-blocks', 'gba-level-map'
PALETTE, OBJECTS, PART = 'gba-level-palette', 'gba-level-objects', 'gba-level-part'
VERSION = 0x00010001
RECORD = 0x28
MAX_LEVELS, MAX_LAYERS, MAX_NAMES = 1024, 4, 4096
BLOCK = 32  # pixels a side
VIEW = 1024  # pixels across a full-size section of a layer
OBJECT = 8


def _word(data, at):
    return struct.unpack_from('<I', data, at)[0]


def names(data):
    """(names, end of their strings) from a level pack, or None."""
    if len(data) < 16 or _word(data, 4) != VERSION:
        return None
    start, found, end = _word(data, 8), [], 0
    for at in range(start, min(len(data)-1, start+2*MAX_NAMES), 2):
        offset = struct.unpack_from('<H', data, at)[0]
        if not offset:
            return (found, end) if found and end > at+2 else None
        stop = data.find(b'\0', start+offset, start+offset+64)
        text = data[start+offset:stop]
        if stop < 0 or not all(0x20 <= c < 0x7f for c in text):
            return None
        found.append(text.decode('ascii').removesuffix('_ENTITY'))
        end = max(end, stop+1)
    return None


def _layer(data, at):
    """A layer's fields and unpacked parts, or None."""
    width, height = data[at+0x18], data[at+0x19]
    parts = [canvas.stored(data, _word(data, at+field)) for field in (0x1c, 0x20, 0x24)]
    remap = data[at+8:at+0x18]
    if not width or not height or not all(parts) or max(remap) > 15:
        return None
    (tiles, _), (cells, _), (blocks, _) = parts
    if len(tiles) % 32 or len(blocks) % 32 or not blocks or len(cells) != width*height*2:
        return None
    numbers = struct.unpack(f'<{width*height}H', cells)
    entries = struct.unpack(f'<{len(blocks)//2}H', blocks)
    if max(n & 0x3fff for n in numbers) >= len(blocks)//32 or max(e & 0x3ff for e in entries) >= len(tiles)//32:
        return None
    return dict(width=width, height=height, remap=remap, tiles=tiles, cells=numbers, entries=entries,
                speed=struct.unpack_from('<2H', data, at+4),
                spans=[(_word(data, at+field), part[1]) for field, part in zip((0x1c, 0x20, 0x24), parts)])


def objects(buckets, records, listed):
    """[(x, y, layer, name)] in bucket order, or None when the chains don't visit every record once."""
    count = len(records)//OBJECT
    if len(buckets) != 512 or len(records) % OBJECT or not 0 < count < 256:
        return None
    found, seen = [], set()
    for bucket in range(256):
        number = buckets[bucket]
        while number != 0xff:
            if number >= count or number in seen:
                return None
            seen.add(number)
            row, across, down, kind = records[number*OBJECT:number*OBJECT+4]
            if kind >= len(listed):
                return None
            # Buckets are keyed by the block's column and row together, so the column comes back out of the key.
            found.append(((bucket ^ row)*BLOCK+(across & 31), row*BLOCK+down, across >> 6, listed[kind]))
            number = buckets[256+number]
    return found if len(seen) == count else None


def _level(data, at, listed):
    """dict(layers, parts) of the level at `at`; `parts` are its own blocks. None when it isn't one."""
    if not 0 <= at <= len(data)-2*RECORD:
        return None
    count, covered = data[at], data[at+1]
    if not 0 < count <= MAX_LAYERS or at+RECORD*(count+1) > len(data):
        return None
    layers = [_layer(data, at+RECORD*(n+1)) for n in range(count)]
    palette = canvas.stored(data, _word(data, at+0x24))
    if not all(layers) or not palette or len(palette[0]) != 512:
        return None
    parts = {}
    for key, field in (('overlay', 4), ('cells', 8), ('buckets', 0x10), ('objects', 0x14), ('list 1', 0x18),
                       ('list 2', 0x1c)):
        offset = _word(data, at+field)
        if offset:
            stored = canvas.stored(data, offset)
            if not stored:
                return None
            parts[key] = (offset, *stored)
    if 'overlay' in parts and (covered >= count or len(parts['overlay'][1]) != layers[covered]['width']
                               * layers[covered]['height']):
        return None
    placed = None
    if 'objects' in parts:
        if 'buckets' not in parts or (placed := objects(parts['buckets'][1], parts['objects'][1], listed)) is None:
            return None
    return dict(layers=layers, parts=parts, objects=placed, covered=covered,
                palette=(_word(data, at+0x24), *palette))


def read(data, listed):
    """[(offset, level)] for every level, or None."""
    count = _word(data, 0) if len(data) >= 16 else 0
    if not 0 < count <= MAX_LEVELS or _word(data, 4) != VERSION or _word(data, 8) != 12+4*count:
        return None
    result = []
    for offset in struct.unpack_from(f'<{count}I', data, 12):
        level = _level(data, offset, listed)
        if not level:
            return None
        result.append((offset, level))
    return result


def sections(layer):
    """How many views a layer has: all of it, then full-size sections when that had to be made smaller."""
    width, height = layer['width']*BLOCK, layer['height']*BLOCK
    if width*height <= formats.MAX_PIXELS:
        return 1
    return 1+(width+VIEW-1)//VIEW


def _kept(blocks, step):
    return (blocks*BLOCK+step-1)//step


def _step(layer):
    """Of how many pixels the view of a whole layer keeps one."""
    step = 1
    while _kept(layer['width'], step)*_kept(layer['height'], step) > formats.MAX_PIXELS:
        step += 1
    return step


def regions(image, start, size, name, *, check=lambda: None):
    """The parts of the level pack filling image[start:start+size], or []."""
    data = image[start:start+size]
    listed = names(data)
    check()
    levels = read(data, listed[0]) if listed else None
    if not levels:
        return []
    common = dict(confidence='validated')
    result, seen = [], set()

    def add(offset, end, path, **fields):
        # Levels share parts; the first level to use one names it.
        if (offset, fields['layout']) not in seen:
            seen.add((offset, fields['layout']))
            result.append(dict(common, offset=start+offset, size=end-offset, archive_path=f'{name}/{path}', **fields))

    entities = _word(data, 8)
    add(0, entities, 'header', kind='container', layout=HEADER, label=f'Level pack ({len(levels)} levels)',
        reason='Every layer has the cells its size asks for, and every cell and tile number is in bounds.')
    add(entities, listed[1], 'entity names', kind='strings', layout=NAMES, media='metadata', pack=start,
        pack_size=size, label=f'Entity names ({len(listed[0])})',
        preview_settings=canvas.shown(start+entities), reason='A list of offsets, each to text that ends with a zero.')
    for number, (offset, level) in enumerate(levels):
        check()
        title = f'Level {number}'
        here = dict(pack=start, pack_size=size, level=number)
        add(offset, offset+RECORD*(len(level['layers'])+1), f'level {number}', kind='container', layout=LEVEL,
            label=f"{title} ({len(level['layers'])} layers)",
            reason='The level pack lists it, and each of its layers and lists unpacks to the size its fields give.')
        at, _, end = level['palette']
        add(at, end, f'level {number}/palette', kind='palette', layout=PALETTE, label=f'{title}, palette (256 colours)',
            palette_at=start+at, frames=1, palettes=1, **here,
            preview_settings=canvas.shown(start+at, width=128, height=128, display_format='BGR555 palette'),
            reason='The level record names it and it holds 256 colours.')
        for n, layer in enumerate(level['layers']):
            step = _step(layer)
            width, height = layer['width']*BLOCK, layer['height']*BLOCK
            (tiles, tiles_end), (cells, cells_end), (blocks, blocks_end) = layer['spans']
            path = f'level {number}/layer {n}'
            said = f"{layer['width']} by {layer['height']} blocks of 32 pixels: {width:,} by {height:,}."
            add(tiles, tiles_end, f'{path} tiles', kind='image', layout=LAYER,
                label=f'{title}, layer {n} ({width:,} by {height:,} pixels)', layer=n, frames=sections(layer), palettes=1,
                **here, preview_settings=canvas.shown(start+tiles, width=_kept(layer['width'], step),
                                                      height=_kept(layer['height'], step),
                                                      display_format='4bpp BGR555'),
                reason=f'The layer record names its tiles, blocks and map. {said}')
            add(blocks, blocks_end, f'{path} blocks', kind='data', layout=BLOCKS,
                label=f"{title}, layer {n} blocks ({len(layer['entries'])//16} of 4 by 4 tiles)",
                reason='Each block is 16 screen entries that name tiles the layer has.')
            add(cells, cells_end, f'{path} map', kind='data', layout=MAP,
                label=f"{title}, layer {n} map ({layer['width']} by {layer['height']} blocks)",
                reason='One block number for every cell of the layer, all in bounds.')
        for key, (at, content, end) in level['parts'].items():
            if key == 'objects':
                add(at, end, f'level {number}/objects', kind='object placements', layout=OBJECTS, media='metadata',
                    label=f"{title}, {len(level['objects'])} objects", **here,
                    preview_settings=canvas.shown(start+at),
                    reason='The buckets lead to every record exactly once, and each names an entity.')
                continue
            label = {'overlay': f"overlay map of layer {level['covered']}", 'cells': f'overlay cells ({len(content)//16})',
                     'buckets': 'object buckets'}.get(key, key)
            add(at, end, f'level {number}/{key}', kind='data', layout=PART, label=f'{title}, {label}',
                reason='The level record names it and it unpacks whole.')
    return result


def _draw(layer, palette, column, columns, step):
    """RGBA rows of `columns` blocks from `column`, keeping one pixel in `step` each way."""
    # A layer's blocks count tiles from its own first one and palettes through its own list.
    banks = [palette[bank*16:bank*16+16] for bank in layer['remap']]
    drawn = {}
    rows = []
    for row in range(layer['height']*4):
        cells = []
        for across in range(column*4, (column+columns)*4):
            cell = layer['cells'][row//4*layer['width']+across//4]
            x, y = across % 4, row % 4
            flip_x, flip_y = bool(cell & 0x4000), bool(cell & 0x8000)
            entry = layer['entries'][(cell & 0x3fff)*16+(3-y if flip_y else y)*4+(3-x if flip_x else x)]
            key = entry ^ (0x400 if flip_x else 0) ^ (0x800 if flip_y else 0)
            if key not in drawn:
                drawn[key] = canvas.tile(layer['tiles'], key & 0x3ff, banks[key >> 12], key & 0x400, key & 0x800)
            cells.append(drawn[key])
        for line in range(8):
            if (row*8+line) % step == 0:
                whole = b''.join([cell[line] for cell in cells])
                rows.append(whole if step == 1 else memoryview(whole).cast('I')[::step].tobytes())
    return rows


def preview(image, asset, selection):
    data = image[asset['pack']:asset['pack']+asset['pack_size']]
    listed = names(data)
    if not listed:
        raise formats.AssetError('The level pack changed. Scan ROM Explorer again.')
    if asset['layout'] == NAMES:
        return canvas.table(asset, 'Entities', ['name'], [dict(name=n) for n in listed[0]], selection,
                            note='Objects in the levels, and the sprites after the first, go by these names.')
    offset = _word(data, 12+4*asset['level'])
    level = _level(data, offset, listed[0])
    if not level:
        raise formats.AssetError('The level changed. Scan ROM Explorer again.')
    if asset['layout'] == PALETTE:
        colours = canvas.colours(level['palette'][1])
        return canvas.png(128, 128, b''.join(b''.join(c*8 for c in colours[y*16:y*16+16])*8 for y in range(16)),
                          '16 palettes of 16 BGR555 colours, one a row. The first colour of each is transparent.')
    if asset['layout'] == OBJECTS:
        rows = [dict(name=name, x=x, y=y, layer=layer) for x, y, layer, name in level['objects']]
        return canvas.table(asset, 'Objects', ['name', 'x', 'y', 'layer'], rows, selection,
                            note='Positions are pixels from the top left of the layer the objects stand on.')
    layer = level['layers'][asset['layer']]
    view = canvas.choice(selection, 'frame', sections(layer))
    palette = canvas.colours(level['palette'][1])
    if view:
        column = (view-1)*VIEW//BLOCK
        columns, step = min(VIEW//BLOCK, layer['width']-column), 1
        note = f'Full-size section {view} of {sections(layer)-1}, from {column*BLOCK:,} pixels across.'
    else:
        column, columns, step = 0, layer['width'], _step(layer)
        note = 'The whole layer.' if step == 1 else (f'The whole layer at 1/{step} of its size. '
                                                     'Choose another frame for a full-size section.')
    rows = _draw(layer, palette, column, columns, step)
    return canvas.png(len(rows[0])//4, len(rows), b''.join(rows), note)
