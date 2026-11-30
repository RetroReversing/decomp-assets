"""Checked row-major images in named LZO cartridge resources."""
import base64
import hashlib
import struct

from .. import formats, lzo1x
from . import lzo_resource_audio

LAYOUT = 'lzo-named-texture'
_REASON = ('The named resource, LZO extent, stored dimensions and exact pixel/palette lengths agree. '
           'The row-major pixel and RGBA5551 palette interpretations are inferred.')
_MULTIPLANE_REASON = ('The checked resource contains a 16-bit color plane followed by a four-bit plane. '
                      'The color interpretation is inferred; the other plane is not rendered.')
_ALPHA_REASON = ('The checked four-bit plane agrees with the color plane transparency bit. '
                 'It is rendered as inferred alpha; the color interpretation is also inferred.')
_INTENSITY4_REASON = ('The resource has a complete four-bit plane without a stored palette. '
                      'Intensity is inferred; its original transparency is not established.')
_MAX_EXPANDED = 64 * 1024 * 1024


def _layout(data):
    if len(data) < 32 or data[:3] != b'wn\x02' or data[3] not in (0, 2, 4):
        return None
    flag, width, height = struct.unpack_from('>3I', data, 4)
    mode = {0: 'ci8', 8: 'rgba5551-be', 16: 'ci4', 17: 'i4', 19: 'rgba5551-be', 24: 'i8'}.get(flag)
    if (not mode or not 1 <= width <= formats.MAX_DIMENSION or not 1 <= height <= formats.MAX_DIMENSION
            or width*height > formats.MAX_PIXELS):
        return None
    row = (width+1)//2 if mode in ('ci4', 'i4') else width*(2 if mode == 'rgba5551-be' else 1)
    pixels = row*height
    options = dict(format=mode, width=width, height=height, offset=32)
    if mode in ('ci4', 'ci8'):
        palette = 32+((pixels+7)&~7)
        if palette+(32 if mode == 'ci4' else 512) != len(data):
            return None
        options.update(palette_offset=palette, palette_format='rgba5551-be')
    elif flag == 19:
        extra = ((width+1)//2)*height
        if 32+((pixels+7)&~7)+extra != len(data):
            return None
    elif 32+((pixels+7)&~7) != len(data) and 32+pixels != len(data):
        return None
    return options


def _alpha_plane(data, options):
    width, height = options['width'], options['height']
    offset = 32+((width*height*2+7)&~7)
    row = (width+1)//2
    alpha = bytearray()
    for y in range(height):
        for x in range(width):
            value = data[offset+y*row+x//2]
            value = value >> 4 if x % 2 == 0 else value & 15
            if not data[32+2*(y*width+x)+1] & 1 and value:
                return None
            alpha.append(value*17)
    return alpha


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    expanded = 0
    for directory in lzo_resource_audio.directories(image, check=check):
        for name, (start, packed, size, codec) in directory.items():
            if not name.endswith(b'.wms') or codec != 4 or expanded+size > _MAX_EXPANDED:
                continue
            check()
            expanded += size
            try:
                data, used = lzo1x.unpack(image[start:start+packed], limit=size)
            except ValueError:
                continue
            if used != packed or len(data) != size or not (options := _layout(data)):
                continue
            flag = int.from_bytes(data[4:8], 'big')
            reason = {17: _INTENSITY4_REASON, 19: _MULTIPLANE_REASON}.get(flag, _REASON)
            if flag == 19 and _alpha_plane(data, options) is not None:
                reason = _ALPHA_REASON
            result.append(dict(offset=start, size=packed, kind='image', media='image',
                               label='Named compressed texture', confidence='validated', layout=LAYOUT,
                               reason=reason, decoded_size=size, decoded_digest=hashlib.sha256(data).hexdigest(),
                               preview_settings=dict(format='auto', source='rom', offset=start,
                                                     display_format=options['format'].upper(),
                                                     width=options['width'], height=options['height'])))
    return result


def preview(image, asset, selection):
    start, packed = asset['offset'], asset['size']
    if not 0 <= start < start+packed <= len(image) or not 0 < asset['decoded_size'] <= _MAX_EXPANDED:
        raise formats.AssetError('The compressed texture changed. Rescan ROM Explorer.')
    try:
        data, used = lzo1x.unpack(image[start:start+packed], limit=asset['decoded_size'])
    except ValueError as exc:
        raise formats.AssetError('The compressed texture changed. Rescan ROM Explorer.') from exc
    if (used != packed or len(data) != asset['decoded_size']
            or hashlib.sha256(data).hexdigest() != asset['decoded_digest']
            or not (options := _layout(data))):
        raise formats.AssetError('The compressed texture changed. Rescan ROM Explorer.')
    flag = int.from_bytes(data[4:8], 'big')
    alpha = _alpha_plane(data, options) if flag == 19 else None
    if alpha is None:
        result = formats.preview(data, options)
        reason = {17: _INTENSITY4_REASON, 19: _MULTIPLANE_REASON}.get(flag, _REASON)
    else:
        pixels, details = formats.texture_pixels(data, options)
        pixels = bytearray(pixels)
        pixels[3::4] = alpha
        png = formats._png(options['width'], options['height'], pixels)
        result = dict(media='image', mime='image/png', details=details,
                      data_url='data:image/png;base64,'+base64.b64encode(png).decode('ascii'))
        reason = _ALPHA_REASON
    result['details']['note'] = reason
    result['settings'] = dict(asset['preview_settings'])
    return result
