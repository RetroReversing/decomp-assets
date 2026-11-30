"""Indexed texture banks in named Iguana archive members."""

import struct

from .. import formats, rnc
from . import iguana_archive

_RECORD = struct.Struct('>10H')
_MAX_TEXTURES = 1024
_REASON = 'Named archive members contain matching texture headers, padded pixels and palettes.'


def _layout(header, pixels, palettes):
    if len(header) < 4:
        return []
    count = int.from_bytes(header[:4], 'big')
    if not 1 <= count <= _MAX_TEXTURES or len(header) != 4 + count * _RECORD.size:
        return []
    result = []
    pixel_offset = palette_offset = 0
    for index in range(count):
        a, b, c, d, bits, width, height, colors, e, f = _RECORD.unpack_from(header, 4 + index * _RECORD.size)
        if (any((a, b, c, d, e, f)) or bits not in (4, 8) or not 1 <= colors <= 1 << bits
                or not 1 <= width <= formats.MAX_DIMENSION or not 1 <= height <= formats.MAX_DIMENSION
                or width * height > formats.MAX_PIXELS):
            return []
        stride = ((width * bits + 63) // 64) * 8
        end = pixel_offset + stride * height
        palette_end = palette_offset + colors * 2
        if end > len(pixels) or palette_end > len(palettes):
            return []
        result.append(dict(bits=bits, width=width, height=height, colors=colors, stride=stride,
                           pixel_offset=pixel_offset, palette_offset=palette_offset))
        pixel_offset = end
        palette_offset = (palette_end + 7) & ~7 if index + 1 < count else palette_end
    return result if pixel_offset == len(pixels) and palette_offset == len(palettes) else []


def _read(image, directory, prefix, check):
    spans = [directory.get(prefix + suffix) for suffix in (b'.txh', b'.txd', b'.txc')]
    if any(span is None for span in spans):
        return None
    (hlo, hhi), (dlo, dhi), (clo, chi) = spans
    try:
        header = iguana_archive.unpack_program(bytes(image[hlo:hhi]))
        palette = rnc.unpack(bytes(image[clo:chi]))
        chunk = rnc.chunked(image, dlo)
        if not chunk or chunk['end'] > dhi or chunk['size'] > formats.MAX_BYTES:
            return None
        pixels = rnc.unpack_chunked(image, chunk, check=check)
    except (rnc.RncError, ValueError):
        return None
    rows = _layout(header, pixels, palette)
    return (rows, pixels, palette) if rows else None


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    for directory in iguana_archive.directories(image, check=check):
        for name in directory:
            if not name.endswith(b'.txh'):
                continue
            prefix = name[:-4]
            decoded = _read(image, directory, prefix, check)
            if not decoded:
                continue
            rows, _, _ = decoded
            first = rows[0]
            lo, hi = directory[name]
            result.append(dict(offset=lo, size=hi-lo, kind='image', media='image',
                               label='Iguana texture bank', confidence='validated', reason=_REASON,
                               layout='iguana-texture-bank', bank=prefix.decode('ascii'),
                               textures=[dict(frames=1, palettes=1,
                                              preview_settings=dict(format=f"ci{row['bits']}",
                                                                    width=row['width'], height=row['height']))
                                         for row in rows], frames=1, palettes=1,
                               preview_settings=dict(format='auto', source='rom', offset=lo,
                                                     width=first['width'], height=first['height'])))
    return result


def preview(image, asset, selection):
    try:
        prefix = asset['bank'].encode('ascii')
        directory = next(d for d in iguana_archive.directories(image)
                         if d.get(prefix + b'.txh', (None,))[0] == asset['offset'])
        decoded = _read(image, directory, prefix, lambda: None)
        if not decoded:
            raise ValueError
        rows, pixels, palettes = decoded
    except (KeyError, UnicodeError, StopIteration, ValueError):
        raise formats.AssetError('The texture bank changed. Scan ROM Explorer again.') from None
    index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(rows)-1)
    for key in ('frame', 'palette', 'mip'):
        formats.integer(selection.get(key, 0), key.capitalize(), 0, 0)
    row = rows[index]
    bits, width, height = row['bits'], row['width'], row['height']
    start = row['palette_offset']
    palette = palettes[start:start + 2 * row['colors']] + bytes(2 * ((1 << bits) - row['colors']))
    start = row['pixel_offset']
    size = (width * bits + 7) // 8
    packed = b''.join(pixels[start + y * row['stride']:start + y * row['stride'] + size] for y in range(height))
    result = formats.preview(palette + packed, dict(format=f'ci{bits}', width=width, height=height,
                                                     palette_format='rgba5551-be', palette_offset=0,
                                                     offset=len(palette)))
    result['details'].update(texture=index, note=_REASON)
    result['settings'] = dict(asset['preview_settings'], texture=index)
    return result
