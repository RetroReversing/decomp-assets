"""Sprite packs, the archive file that holds every animated sprite of a game.

The header is the words 0x00010001, a sprite count and the palettes' offset (halfwords), the tiles' offset, then an
offset per sprite. The palettes are a count and 16 BGR555 colours each; the 4bpp tiles follow them and end where the
first sprite starts.

A sprite is an animation count, the offset of its palette numbers and zero, then an offset per animation. An
animation is a frame count, flags and a speed, then a word per frame whose low half is the frame's offset. A frame is
a piece count, its hot spot and size, and pieces: x, y, the hardware's shape and size, which of the sprite's palettes,
its own length, its width and a tile number for each 8 by 8 cell.

A pack is accepted only when every offset lands, every piece has as many tiles as its shape, and the sprites between
them use the pool up to its last tile. Names come from the level pack of the same archive (levels.py), which lists one
entity for every sprite after an empty first name.
"""
import struct

from .. import formats
from . import canvas

HEADER, SPRITE, TILES, PALETTES = 'gba-sprite-pack', 'gba-sprite', 'gba-sprite-tiles', 'gba-sprite-palettes'
VERSION = 0x00010001
MAX_SPRITES, MAX_PALETTES = 4096, 4096
SHEET = 32  # tiles across a sheet of a sprite's tiles
# The hardware's (shape, size) as pixels.
SIZES = {0: ((8, 8), (16, 16), (32, 32), (64, 64)), 1: ((16, 8), (32, 8), (32, 16), (64, 32)),
         2: ((8, 16), (8, 32), (16, 32), (32, 64))}


def _halves(data, at, count):
    return struct.unpack_from(f'<{count}H', data, at)


def header(data):
    """dict(offsets, palettes, palette_count, tiles, pool) of a pack, or None."""
    if len(data) < 16:
        return None
    version, count, palettes, tiles = struct.unpack_from('<IHHI', data)
    if (version != VERSION or not 0 < count <= MAX_SPRITES or palettes != 12+4*count
            or palettes+4 > len(data)):
        return None
    offsets = struct.unpack_from(f'<{count}I', data, 12)
    colours = struct.unpack_from('<I', data, palettes)[0]
    if (not 0 < colours <= MAX_PALETTES or tiles != palettes+4+colours*32 or not tiles < offsets[0] < len(data)
            or (offsets[0]-tiles) % 32 or any(a >= b for a, b in zip(offsets, (*offsets[1:], len(data))))):
        return None
    return dict(offsets=offsets, palettes=palettes, palette_count=colours, tiles=tiles, pool=(offsets[0]-tiles)//32)


def pieces(data, at, end, palettes, pool):
    """[(x, y, width, height, palette, tiles)] of the frame at `at`, placed around its hot spot, or None."""
    if at+12 > end:
        return None
    count, first, left, top = data[at], data[at+5], data[at+6], data[at+7]
    found, at = [], at+first
    for _ in range(count):
        if at+8 > end:
            return None
        x, y, shape, palette, length, _width = data[at:at+6]
        if shape >> 2 not in SIZES or shape >> 4 or palette >= palettes:
            return None
        width, height = SIZES[shape >> 2][shape & 3]
        cells = width*height//64
        if length != 6+2*cells or at+length > end:
            return None
        tiles = _halves(data, at+6, cells)
        if max(tiles) >= pool:
            return None
        found.append((x-left, y-top, width, height, palette, tiles))
        at += length
    return found


def sprite(data, pack, index):
    """dict(palettes, animations): each animation the pieces of its frames. None when anything is out of bounds."""
    start = pack['offsets'][index]
    end = (*pack['offsets'], len(data))[index+1]
    if start+8 > end:
        return None
    count, names_at, zero = _halves(data, start, 3)
    if not count or zero or names_at != 6+2*count or start+names_at+2 > end:
        return None
    offsets = _halves(data, start+6, count)
    listed = (offsets[0]-names_at)//2
    if listed < 1 or start+offsets[0] > end:
        return None
    palettes = _halves(data, start+names_at, listed)
    if max(palettes) >= pack['palette_count']:
        return None
    animations, known = [], {}
    for offset in offsets:
        at = start+offset
        if at+4 > end or not data[at] or at+4+4*data[at] > end:
            return None
        frames = []
        for n in range(data[at]):
            frame = at+_halves(data, at+4+4*n, 1)[0]
            if frame not in known:
                known[frame] = pieces(data, frame, end, listed, pack['pool'])
            if known[frame] is None:
                return None
            frames.append(known[frame])
        animations.append(frames)
    return dict(palettes=palettes, animations=animations)


def _bounds(animations):
    """(left, top, width, height) that hold every frame, so an animation doesn't jump about."""
    boxes = [(x, y, x+w, y+h) for frames in animations for frame in frames for x, y, w, h, _, _ in frame]
    if not boxes:
        return 0, 0, 8, 8
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return left, top, max(b[2] for b in boxes)-left, max(b[3] for b in boxes)-top


def _sheet(count):
    """(columns, rows) of tiles in the sheet of `count` tiles."""
    columns = min(count, SHEET)
    return columns, min((count+columns-1)//columns, formats.MAX_PIXELS//(columns*64))


def _count(number, noun):
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def regions(image, start, size, name, *, names=(), check=lambda: None):
    """The parts of the sprite pack filling image[start:start+size], or []."""
    data = image[start:start+size]
    pack = header(data)
    if not pack:
        return []
    count = len(pack['offsets'])
    called = [n.lower().replace('_', ' ') for n in names[1:]] if len(names) == count+1 else []
    found, tiles, reached = [], [], 0
    common = dict(confidence='validated')
    for index, at in enumerate(pack['offsets']):
        check()
        record = sprite(data, pack, index)
        if not record:
            return []
        title = f"Sprite {index}{f': {called[index]}' if called and called[index] else ''}"
        path = f"{name}/sprite {index}{f' {called[index]}' if called and called[index] else ''}"
        frames = sum(map(len, record['animations']))
        _, _, width, height = _bounds(record['animations'])
        length = (*pack['offsets'], len(data))[index+1]-at
        here = dict(common, archive_path=path, pack=start, pack_size=size, sprite=index)
        found.append(dict(here, offset=start+at, size=length, kind='image', layout=SPRITE,
                          label=f"{title} ({_count(len(record['animations']), 'animation')}, {_count(frames, 'frame')})",
                          frames=frames, palettes=1, animations=[len(a) for a in record['animations']],
                          preview_settings=canvas.shown(start+at, width=width, height=height,
                                                        display_format='4bpp sprite'),
                          reason='Every animation, frame and piece lands inside the record, and every tile in the pool.'))
        last = max((max(p[5]) for a in record['animations'] for f in a for p in f), default=-1)+1
        if last > reached:
            columns, rows = _sheet(last-reached)
            tile_at = start+pack['tiles']+reached*canvas.TILE_BYTES
            tiles.append(dict(here, offset=tile_at, size=(last-reached)*canvas.TILE_BYTES, kind='image', layout=TILES,
                              label=f"{title}, {_count(last-reached, 'tile')}", frames=1, palettes=1, tiles=last-reached,
                              preview_settings=canvas.shown(tile_at, width=columns*8, height=rows*8,
                                                            display_format='4bpp tiles'),
                              reason='The tiles this sprite is the first to draw. Later sprites may draw them again.'))
            reached = last
    if reached != pack['pool']:
        return []
    at = start+pack['palettes']
    return [dict(common, offset=start, size=pack['palettes'], kind='container', layout=HEADER, archive_path=name,
                 label=f"Sprite pack ({count} sprites, {pack['pool']:,} tiles)",
                 reason='Every sprite, animation, frame and tile number it holds is in bounds, and no tile is left over.'),
            dict(common, offset=at, size=pack['tiles']-pack['palettes'], kind='palette', layout=PALETTES,
                 archive_path=f'{name}/palettes', label=f"Sprite palettes ({pack['palette_count']} of 16 colours)",
                 pack=start, pack_size=size, frames=1, palettes=1, rows=pack['palette_count'],
                 preview_settings=canvas.shown(at, width=128, height=pack['palette_count']*8,
                                               display_format='BGR555 palette'),
                 reason='The pack header gives where they start, and their count where the tiles begin.'),
            *found, *tiles]


def _frame(data, pack, record, frame):
    left, top, width, height = _bounds(record['animations'])
    if width*height > formats.MAX_PIXELS:
        raise formats.AssetError('The sprite is too large to preview.')
    pixels = bytearray(width*height*4)
    # The first piece of a frame is drawn over the later ones.
    for x, y, wide, _, palette, tiles in reversed(frame):
        at = pack['palettes']+4+record['palettes'][palette]*32
        bank = canvas.colours(data[at:at+32])
        for n, number in enumerate(tiles):
            rows = canvas.tile(data[pack['tiles']+number*32:pack['tiles']+number*32+32], 0, bank)
            across, down = x-left+n % (wide//8)*8, y-top+n//(wide//8)*8
            for line, row in enumerate(rows):
                to = ((down+line)*width+across)*4
                for px in range(0, 32, 4):
                    if row[px+3]:
                        pixels[to+px:to+px+4] = row[px:px+4]
    return width, height, bytes(pixels)


def preview(image, asset, selection):
    data = image[asset['pack']:asset['pack']+asset['pack_size']]
    pack = header(data)
    if not pack:
        raise formats.AssetError('The sprite pack changed. Scan ROM Explorer again.')
    if asset['layout'] == PALETTES:
        banks = [canvas.colours(data[at:at+32]) for at in range(pack['palettes']+4, pack['tiles'], 32)]
        return canvas.png(128, len(banks)*8, b''.join(b''.join(c*8 for c in bank)*8 for bank in banks),
                          'One palette of 16 BGR555 colours a row. The first colour is transparent.')
    record = sprite(data, pack, asset['sprite'])
    if not record:
        raise formats.AssetError('The sprite changed. Scan ROM Explorer again.')
    if asset['layout'] == TILES:
        first = (asset['offset']-asset['pack']-pack['tiles'])//32
        columns, rows = _sheet(asset['tiles'])
        at = pack['palettes']+4+record['palettes'][0]*32
        bank = canvas.colours(data[at:at+32])
        lines = []
        for row in range(rows):
            cells = [canvas.tile(data[pack['tiles']+n*32:pack['tiles']+n*32+32], 0, bank)
                     if n < first+asset['tiles'] else [canvas.CLEAR*8]*8
                     for n in range(first+row*columns, first+(row+1)*columns)]
            lines += [b''.join(cell[y] for cell in cells) for y in range(8)]
        return canvas.png(columns*8, rows*8, b''.join(lines),
                          "The tiles in stored order and the sprite's first palette; the sprite itself puts them together.")
    frames = [(a, n, frame) for a, frames in enumerate(record['animations']) for n, frame in enumerate(frames)]
    animation, number, frame = frames[canvas.choice(selection, 'frame', len(frames))]
    width, height, pixels = _frame(data, pack, record, frame)
    return canvas.png(width, height, pixels, f"Animation {animation+1} of {len(record['animations'])}, "
                      f"frame {number+1} of {len(record['animations'][animation])}.")
