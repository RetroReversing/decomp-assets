"""Drawing 4bpp GBA tiles: colours, one tile's rows, and the PNG or table a preview returns."""
import base64
import struct

from .. import formats
from . import lzw

TILE_BYTES = 32
CLEAR = bytes(4)
PAGE = 100
SHEET = 32  # tiles across a sheet


def colours(data):
    """RGBA colours of BGR555 palette bytes, the first of every 16 transparent as the hardware draws it."""
    return [CLEAR if i % 16 == 0 else bytes(((v & 31)*255//31, (v >> 5 & 31)*255//31, (v >> 10 & 31)*255//31, 255))
            for i, (v,) in enumerate(struct.iter_unpack('<H', data))]


def tile(data, index, bank, flip_x=False, flip_y=False):
    """The eight rows of tile `index` as RGBA bytes, in the 16 colours of `bank`; clear when the tile isn't there."""
    raw = data[index*TILE_BYTES:(index+1)*TILE_BYTES]
    if len(raw) != TILE_BYTES:
        return [CLEAR*8]*8
    rows = []
    for y in range(8):
        pixels = [bank[c] for byte in raw[y*4:y*4+4] for c in (byte & 15, byte >> 4)]
        rows.append(b''.join(reversed(pixels) if flip_x else pixels))
    return rows[::-1] if flip_y else rows


def wide_tile(data, index, colours):
    """The eight rows of 256-colour tile `index`."""
    raw = data[index*64:index*64+64]
    if len(raw) != 64:
        return [CLEAR*8]*8
    return [b''.join([colours[c] for c in raw[y:y+8]]) for y in range(0, 64, 8)]


def sheet(count):
    """(columns, rows) of a sheet of `count` tiles."""
    columns = min(count, SHEET)
    return columns, min((count+columns-1)//columns, formats.MAX_PIXELS//(columns*64))


def tiles(data, depth, colours, columns, rows):
    """RGBA lines of the tiles in stored order."""
    lines = []
    for row in range(rows):
        cells = [tile(data, n, colours) if depth == 4 else wide_tile(data, n, colours)
                 for n in range(row*columns, (row+1)*columns)]
        lines += [b''.join([cell[y] for cell in cells]) for y in range(8)]
    return lines


def greys(count):
    """A ramp for pixels whose colours aren't known, the first clear."""
    return [CLEAR]+[bytes((v, v, v, 255)) for v in (40+215*i//(count-1) for i in range(1, count))]


def chosen(image, asset, selection, count, *, opaque=False):
    """(colours, note) for the asset's `colours`, offsets of BGR555 palettes, and the one the control asks for."""
    places = asset.get('colours') or []
    if not places:
        return greys(count), 'Nothing says which palette it uses, so the pixels are shown as greys.'
    number = choice(selection, 'palette', len(places))
    raw = image[places[number]:places[number]+count*2]
    found = colours(raw+bytes(count*2-len(raw)))
    # In 256 colours only the very first is transparent, and in a bitmap that fills the screen none is.
    for n in range(0 if opaque else 16, count, 16):
        found[n] = colours(b'\0\0'+raw[n*2:n*2+2])[-1] if n*2+2 <= len(raw) else CLEAR
    return found, f'Colours from {places[number]:#x}' + (
        f', palette {number+1} of {len(places)} the code loads for it.' if len(places) > 1 else '.')


def stored(image, start, limit=lzw.MAX_SIZE):
    """(bytes, end) of a block the games load either way: an `LZW.` stream, or a size word and that many bytes."""
    if start < 0 or start+4 > len(image):
        return None
    if image[start:start+4] == lzw.MAGIC:
        return lzw.decode(image, start, limit=limit)
    size = struct.unpack_from('<I', image, start)[0]
    if not 0 < size <= limit or start+4+size > len(image):
        return None
    return bytes(image[start+4:start+4+size]), start+4+size


def png(width, height, pixels, note):
    data = formats._png(width, height, pixels)
    return dict(media='image', mime='image/png', details=dict(width=width, height=height, format='PNG', note=note),
                data_url='data:image/png;base64,'+base64.b64encode(data).decode('ascii'))


def choice(selection, key, count):
    """The control's value, or 0 when nothing was chosen."""
    value = selection.get(key)
    return formats.integer(0 if value in (None, '', 'none') else value, key.capitalize(), 0, max(0, count-1))


def table(asset, title, columns, rows, selection, fields=None, note=None):
    """A page of `rows` as the inspector shows them."""
    page = formats.integer(selection.get('record_page') or 0, 'Page', 0, max(0, (len(rows)-1)//PAGE))
    shown = [dict(row, index=n) for n, row in enumerate(rows)][page*PAGE:(page+1)*PAGE]
    return dict(media='metadata', title=asset['label'], fields=fields or {}, note=note,
                settings=asset['preview_settings'],
                table=dict(title=title, total=len(rows), page=page, page_size=PAGE, columns=['index', *columns],
                           rows=shown))


def shown(offset, **settings):
    """The preview settings that send a region back to its own recogniser."""
    return dict(format='auto', source='rom', offset=offset, **settings)
