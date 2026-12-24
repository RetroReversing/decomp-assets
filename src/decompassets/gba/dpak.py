"""`DPAK` archives: a self-checking directory of files laid end to end.

The header is the magic, a little-endian file count and eight more bytes, then 16 bytes per file: a type, the offset
from the archive's start, the size and zero. The first file starts where the directory ends and each next one where
the last stopped, which rejects a magic found by chance.

A picture is a file of four halfwords (tile count, bytes per tile, rows, words per row), the map's offset, the tiles'
offset and 0x53, then an `LZW.` palette of 256 BGR555 colours, the `LZW.` 4bpp tiles and the map: GBA screen entries
(tile, two flips, 16-colour row), packed or not. The other files are told apart by their own structure: a sprite pack
(sprites.py), a level pack (levels.py), a stage's height map or a recorded demo (stage_tables.py).
"""
import base64
import re
import struct

from .. import formats
from . import levels, lzw, sprites, stage_tables

LAYOUT = 'gba-dpak'
TILES, PALETTE, MAP = 'gba-picture-tiles', 'gba-picture-palette', 'gba-picture-map'
MAGIC = b'DPAK'
MAX_FILES = 4096
TILE_BYTES = 32


def directory(image, start):
    """[(type, offset, size)] with offsets from `start`, or None when this is not a whole archive."""
    if image[start:start+4] != MAGIC or start+16 > len(image):
        return None
    count = struct.unpack_from('<H', image, start+4)[0]
    if not 0 < count <= MAX_FILES or start+16+count*16 > len(image):
        return None
    reached, files = 16+count*16, []
    for index in range(count):
        kind, offset, size, zero = struct.unpack_from('<4I', image, start+16+index*16)
        if zero or offset != reached or not size or start+offset+size > len(image):
            return None
        files.append((kind, offset, size))
        reached += size
    return files


def picture(image, start, size, streams):
    """The parts of the picture filling image[start:start+size], or None."""
    if size < 24 or start+16 not in streams:
        return None
    tiles, tile_bytes, rows, words, map_at, tiles_at, marker = struct.unpack_from('<4HIHH', image, start)
    if tile_bytes != TILE_BYTES or marker != 0x53 or not tiles or not rows or not words:
        return None
    palette, pixels = streams[start+16], streams.get(start+tiles_at)
    if len(palette[0]) != 512 or not pixels or len(pixels[0]) != tiles*TILE_BYTES or not tiles_at < map_at < size:
        return None
    cells = rows*words*4
    packed = streams.get(start+map_at)
    if packed:
        if len(packed[0]) != cells or packed[1] > start+size:
            return None
        map_size = packed[1]-start-map_at
    elif map_at+cells == size:
        map_size = cells
    else:
        return None
    return dict(tiles=tiles, rows=rows, columns=words*2, tiles_at=start+tiles_at, map_at=start+map_at,
                palette_size=palette[1]-start-16, tiles_size=pixels[1]-start-tiles_at, map_size=map_size,
                packed_map=bool(packed))


def _picture_regions(start, parts, name):
    at = start+16
    common = dict(confidence='validated', archive_path=name)
    said = 'The picture header names it, and it unpacks to the size the tile count or map dimensions give.'

    def shown(offset):
        return dict(format='auto', source='rom', offset=offset)

    return [
        dict(common, offset=start, size=16, kind='data', layout=LAYOUT, label=f'{name}, picture header',
             reason='Tile count, map size and the offsets of its parts.'),
        dict(common, offset=at, size=parts['palette_size'], kind='palette', layout=PALETTE,
             label=f'{name}, palette (256 colours)', palette_at=at, frames=1, palettes=1, reason=said,
             preview_settings=dict(shown(at), width=128, height=128, display_format='BGR555 palette')),
        dict(common, offset=parts['tiles_at'], size=parts['tiles_size'], kind='image', layout=TILES,
             label=f"{name}, picture ({parts['tiles']:,} 4bpp tiles)", palette_at=at, tiles=parts['tiles'],
             frames=1, palettes=1,
             map_at=parts['map_at'], packed_map=parts['packed_map'], rows=parts['rows'], columns=parts['columns'],
             preview_settings=dict(shown(parts['tiles_at']), width=parts['columns']*8, height=parts['rows']*8,
                                   display_format='4bpp BGR555'),
             reason=said),
        dict(common, offset=parts['map_at'], size=parts['map_size'], kind='data', layout=MAP,
             label=f"{name}, {parts['columns']} by {parts['rows']} screen map", reason=said),
    ]


def regions(image, streams, *, check=lambda: None):
    result = []
    for match in re.finditer(re.escape(MAGIC), image):
        check()
        start = match.start()
        files = None if start % 4 else directory(image, start)
        if not files:
            continue
        archive = f'dpak {start:#x}'
        parts, members = [], []
        # A level pack names the sprites that another file of the archive holds.
        listed = next((found[0] for _, offset, size in files
                       if (found := levels.names(image[start+offset:start+offset+size]))), ())
        for index, (_, offset, size) in enumerate(files):
            check()
            name, at = f'{archive}/{index}', start+offset
            if found := picture(image, at, size, streams):
                what, inside = 'picture', _picture_regions(at, found, name)
            elif inside := sprites.regions(image, at, size, name, names=listed, check=check):
                what = 'sprite pack'
            elif inside := levels.regions(image, at, size, name, check=check):
                what = 'level pack'
            else:
                inside = stage_tables.regions(image, at, size, name)
                what = {'collision': 'height map', 'demo': 'demo'}[inside[0]['kind']] if inside else ''
            parts += inside
            members.append(dict(offset=at, size=size, kind='archive file', layout=LAYOUT,
                                label=f"{archive}, file {index}{f' ({what})' if what else ''}",
                                archive_path=name, confidence='validated',
                                reason=f'The DPAK archive at {start:#x} lists this file, its start and its size.'))
        end = files[-1][1]+files[-1][2]
        header = dict(offset=start, size=16+len(files)*16, kind='container', layout=LAYOUT,
                      label=f'DPAK archive ({len(files):,} files)', confidence='validated', archive_path=archive,
                      archive_size=end, reason='The files follow the directory and each other with no gap or overlap.')
        # A file's parts come before the file that holds them: where both start, the part names the bytes.
        result += [header]+parts+members
    return result


def _colour(value):
    return bytes(((value & 31)*255//31, (value >> 5 & 31)*255//31, (value >> 10 & 31)*255//31, 255))


def preview(image, asset):
    """The picture as its screen map arranges the tiles, or the palette's 256 swatches."""
    palette = lzw.decode(image, asset['palette_at'])
    if not palette or len(palette[0]) != 512:
        raise formats.AssetError('The palette no longer unpacks. Scan ROM Explorer again.')
    colours = [_colour(value) for value, in struct.iter_unpack('<H', palette[0])]
    if asset['layout'] == PALETTE:
        cell, columns, rows = 8, 16, 16
        width, height = columns*cell, rows*cell
        pixels = b''.join(colours[(y//cell)*columns+x//cell] for y in range(height) for x in range(width))
        note = 'BGR555 palette of 256 colours.'
    else:
        tiles = lzw.decode(image, asset['offset'])
        columns, rows = asset['columns'], asset['rows']
        size = columns*rows*2
        if asset['packed_map']:
            packed = lzw.decode(image, asset['map_at'])
            screen = packed[0] if packed else b''
        else:
            screen = image[asset['map_at']:asset['map_at']+size]
        if not tiles or len(tiles[0]) != asset['tiles']*TILE_BYTES or len(screen) != size:
            raise formats.AssetError('The picture no longer unpacks. Scan ROM Explorer again.')
        data = tiles[0]
        width, height = columns*8, rows*8
        if width*height > formats.MAX_PIXELS:
            raise formats.AssetError('The picture is too large to preview.')
        canvas = bytearray(width*height*4)
        for index, (entry,) in enumerate(struct.iter_unpack('<H', screen)):
            tile, flip_x, flip_y, row_of = entry & 0x3ff, entry & 0x400, entry & 0x800, entry >> 12
            if tile >= asset['tiles']:
                continue  # A cell past the tiles the file carries draws nothing here.
            for y in range(8):
                at = tile*TILE_BYTES+(7-y if flip_y else y)*4
                line = data[at:at+4]
                for x in range(8):
                    source = 7-x if flip_x else x
                    colour = line[source//2] >> (4 if source & 1 else 0) & 15
                    to = ((index//columns*8+y)*width+index % columns*8+x)*4
                    canvas[to:to+4] = colours[row_of*16+colour]
        pixels = bytes(canvas)
        note = 'Drawn from its screen map, including the columns that lie off the 240-pixel screen.'
    png = formats._png(width, height, pixels)
    return dict(media='image', mime='image/png', details=dict(width=width, height=height, format='PNG', note=note),
                data_url='data:image/png;base64,'+base64.b64encode(png).decode('ascii'))
