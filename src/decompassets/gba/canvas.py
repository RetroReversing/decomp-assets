"""Drawing 4bpp GBA tiles: colours, one tile's rows, and the PNG or table a preview returns."""
import base64
import struct

from .. import formats
from . import lzw

TILE_BYTES = 32
CLEAR = bytes(4)
PAGE = 100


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
    return formats.integer(0 if value in (None, '') else value, key.capitalize(), 0, max(0, count-1))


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
