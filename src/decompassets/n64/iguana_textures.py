"""Read indexed bitmap sets from Iguana's RNC method-1 resource containers."""

import re
import struct

from .. import formats, rnc

_MAGIC = b'RNC\x81'
_LABEL = b'x_bitmap : index set'
_INDEX = re.compile(re.escape(_LABEL.ljust(32, b'\0') + struct.pack('<III', 999, 34, 0) + b'~~~~'))
_DATA = _LABEL.ljust(32, b'\0') + struct.pack('<II', 0xcdcdcdcd, 34)
_RECORD = struct.Struct('<9H4I')
_INDEXED_LABEL = b'x_bitmap : indexed set'
_INDEXED_INDEX = _INDEXED_LABEL.ljust(32, b'\0') + struct.pack('<III', 999, 28, 0) + b'~~~~'
_INDEXED_DATA = _INDEXED_LABEL.ljust(32, b'\0') + struct.pack('<II', 0xcdcdcdcd, 28)
_INDEXED_RECORD = struct.Struct('<6H4I')
_MAX_TEXTURES = 1024
_REASON = 'Decoded Iguana bitmap set with matching index records, pixel extents and any palette sizes.'


def unpack(image, offset, *, check=lambda:None, with_page_size=False):
    if not 0 <= offset <= len(image)-20 or image[offset:offset+4] != _MAGIC:
        raise rnc.RncError('Missing Iguana RNC resource header.')
    expanded, packed, chunks = struct.unpack_from('>IIH', image, offset+4)
    start = offset+18+2*chunks
    end = start+packed
    if (not 0 < expanded <= rnc.MAX_OUTPUT or not 2 <= packed <= rnc.MAX_OUTPUT
            or not 1 <= chunks <= 8192 or end > len(image)):
        raise rnc.RncError('Invalid Iguana RNC resource extent.')
    if chunks == 1:
        candidates = [max(8192, (expanded+255)//256*256)] if expanded <= 32768 else []
    else:
        low = max(256, (expanded+chunks-1)//chunks)
        high = min(32768, (expanded-1)//(chunks-1))
        candidates = range((low+255)//256*256, high+1, 256)
    if len(candidates) > 128:
        raise rnc.RncError('Iguana RNC page size is ambiguous.')
    matches = []
    for page_size in candidates:
        check()
        layout = rnc.chunked(image, offset, chunk_bytes=page_size)
        if not layout or len(layout['chunks']) != chunks or layout['end'] > end:
            continue
        try:
            output = rnc.unpack_chunked(image, layout, check=check)
        except rnc.RncError:
            continue
        matches.append((output, page_size))
        if len(matches) > 1:
            raise rnc.RncError('Iguana RNC page size is ambiguous.')
    if not matches:
        raise rnc.RncError('Iguana RNC page exceeds the resource extent or cannot be decoded.')
    output, page_size = matches[0]
    return (output, end-offset, page_size) if with_page_size else (output, end-offset)


def _records(data, start, count, base):
    textures = []
    for offset in range(start, start+count*_RECORD.size, _RECORD.size):
        _, _, _, _, frames, width, height, pitch, rows, size, colors, palette, pixels = _RECORD.unpack_from(data, offset)
        mode = {32:'ci4', 512:'ci8'}.get(colors)
        if (not mode or frames != 1 or not width <= pitch <= formats.MAX_DIMENSION
                or not height <= rows <= formats.MAX_DIMENSION
                or not 1 <= width <= formats.MAX_DIMENSION or not 1 <= height <= formats.MAX_DIMENSION
                or width*height > formats.MAX_PIXELS
                or size != ((pitch+1)//2 if mode=='ci4' else pitch)*rows
                or pixels != palette+colors or base+pixels+size > len(data)):
            return []
        settings = dict(format=mode, width=width, height=height, offset=base+pixels,
                        palette_offset=base+palette, palette_format='rgba5551-be')
        stride = (pitch+1)//2 if mode=='ci4' else pitch
        textures.append(dict(preview_settings=settings, frames=1, palettes=1, stride=stride))
    return textures


def layout(data):
    if data[:8] != b'!IgUaNa!':
        return []
    items = []
    for index in _INDEX.finditer(data):
        start = index.end()
        limit = min(len(data), start+_MAX_TEXTURES*_RECORD.size+6+len(_DATA))
        marker = data.find(_DATA, start, limit)
        if marker < 0 or marker+288 > len(data):
            continue
        count, = struct.unpack_from('<I', data, marker+40)
        finish = start+count*_RECORD.size
        if (not 1 <= count <= _MAX_TEXTURES or finish >= marker
                or data[finish:marker] not in (b'~~', b'~~~~', b'~~~~~~')
                or data[marker+272:marker+288] != struct.pack('<III', 999, 1, 0)+b'~~~~'):
            continue
        items.extend(_records(data, start, count, marker+288))
    for index in re.finditer(re.escape(_INDEXED_INDEX), data):
        start = index.end()
        limit = min(len(data), start+_MAX_TEXTURES*_INDEXED_RECORD.size+5+len(_INDEXED_DATA))
        marker = data.find(_INDEXED_DATA, start, limit)
        if marker < 0 or marker+288 > len(data):
            continue
        count, = struct.unpack_from('<I', data, marker+40)
        finish = start+count*_INDEXED_RECORD.size
        if (not 1 <= count <= _MAX_TEXTURES or finish > marker
                or data[finish:marker] not in (b'', b'~~~~')
                or data[marker+272:marker+288] != struct.pack('<III', 999, 1, 0)+b'~~~~'):
            continue
        found = _indexed_records(data, start, count, marker+288)
        items.extend(found)
    return items


def _indexed_records(data, start, count, base):
    items = []
    cursor = 0
    modes = {290: ('i4', 0, 16), 291: ('i8', 0, 256), 788: ('ci4', 32, 16),
             790: ('ci4', 32, 16), 798: ('ci8', 512, 256), 800: ('ci8', 512, 256)}
    for offset in range(start, start+count*_INDEXED_RECORD.size, _INDEXED_RECORD.size):
        fmt, flags, width, height, pitch, rows, size, colors, palette, pixels = _INDEXED_RECORD.unpack_from(data, offset)
        if fmt not in modes:
            return []
        mode, expected_colors, expected_flags = modes[fmt]
        stride = (pitch+1)//2 if mode.endswith('4') else pitch
        if (flags != expected_flags or colors != expected_colors or not 1 <= width <= pitch <= formats.MAX_DIMENSION
                or not 1 <= height <= rows <= formats.MAX_DIMENSION or width*height > formats.MAX_PIXELS
                or size != stride*rows or palette != cursor or pixels != palette+colors
                or base+pixels+size > len(data)):
            return []
        settings = dict(format=mode, width=width, height=height, offset=base+pixels)
        if colors:
            settings.update(palette_offset=base+palette, palette_format='rgba5551-be')
        items.append(dict(preview_settings=settings, frames=1, palettes=1, stride=stride))
        cursor = pixels+size
    return items if data[base+cursor:base+cursor+4] == b'byte' else []


def regions(image, *, models=None, check=lambda:None, progress=lambda _:None):
    from . import iguana_models, iguana_skin_models

    assets = []
    expanded = 0
    for hit in re.finditer(re.escape(_MAGIC), image):
        check()
        offset = hit.start()
        if offset%2 or offset+20 > len(image):
            continue
        size = int.from_bytes(image[offset+4:offset+8], 'big')
        if not 0 < size <= rnc.MAX_OUTPUT:
            continue
        if expanded+size > 48*1024*1024:
            break
        expanded += size
        try:
            data, extent, page_size = unpack(image, offset, check=check, with_page_size=True)
        except rnc.RncError:
            continue
        if models is not None:
            if model := iguana_models.asset(image,data,offset,extent,chunk_bytes=page_size,check=check):
                models.append(model)
            if model := iguana_skin_models.asset(image, data, offset, extent, check=check):
                models.append(model)
        items = layout(data)
        if items:
            first = items[0]['preview_settings']
            display_format = ' / '.join(sorted({item['preview_settings']['format'].upper() for item in items}))
            assets.append(dict(offset=offset, size=extent, kind='image', media='image',
                               label='Iguana indexed bitmap set', confidence='validated', reason=_REASON,
                               layout='iguana-indexed-bitmaps', textures=items, frames=1, palettes=1,
                               preview_settings=dict(format='auto', source='rom', offset=offset,
                                                     display_format=display_format,
                                                     width=first['width'], height=first['height'])))
    return assets


def preview(image, asset, selection):
    try:
        data, _ = unpack(image, asset['offset'])
        items = layout(data)
    except rnc.RncError as exc:
        raise formats.AssetError('The Iguana resource could not be decoded. Rescan ROM Explorer.') from exc
    if not items:
        raise formats.AssetError('The Iguana bitmap layout no longer matches. Rescan ROM Explorer.')
    index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(items)-1)
    for key in ('frame', 'palette', 'mip'):
        formats.integer(selection.get(key, 0), key.capitalize(), 0, 0)
    settings = dict(items[index]['preview_settings'])
    end = settings['offset']
    swap = bytearray(data[settings['palette_offset']:end]) if 'palette_offset' in settings else bytearray()
    if swap:
        swap[::2], swap[1::2] = swap[1::2], swap[::2]
    stride = items[index]['stride']
    width = (settings['width']+1)//2 if settings['format'].endswith('4') else settings['width']
    pixels = b''.join(data[at:at+width] for at in range(end,end+stride*settings['height'],stride))
    options = dict(settings, offset=len(swap))
    if swap:
        options['palette_offset'] = 0
    result = formats.preview(bytes(swap)+pixels, options)
    result['details'].update(texture=index, note=_REASON)
    result['settings'] = dict(asset['preview_settings'], texture=index)
    return result
