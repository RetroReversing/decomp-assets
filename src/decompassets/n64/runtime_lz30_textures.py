"""Captured indexed textures backed by size-prefixed compressed resources."""

import hashlib

from .. import formats
from . import lz30, runtime_task_textures

LAYOUT = 'runtime-lz30-textures'
_MAX_EXPANDED = 512*1024*1024


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    """Require complete captured pixels to match one decoded resource."""
    unique = {}
    for pixels, palette, item in runtime_task_textures.observations(snapshots, check=check):
        if (item['fmt'] != 'ci4' or item['swapped'] or palette is None or len(palette) != 32
                or not 128 <= len(pixels) <= 65536 or len(set(pixels)) < 4):
            continue
        key = pixels, palette, item['width'], item['height'], item['palette_format']
        unique[key] = (pixels, palette, item)
    if not unique:
        return []
    descriptors = lz30.descriptors(image, check=check)
    found = []
    expanded = 0
    for number, (start, end) in enumerate(descriptors):
        check()
        if not number % 32:
            progress(dict(phase='Checking captured compressed textures', done=number, total=len(descriptors)))
        try:
            data, used = lz30.decode(memoryview(image)[start:end], check=check)
        except formats.AssetError:
            continue
        expanded += len(data)
        if expanded > _MAX_EXPANDED:
            break
        textures = []
        for pixels, palette, item in unique.values():
            at = data.find(pixels)
            if at < 0 or data.find(pixels, at+1) >= 0:
                continue
            width, height = item['width'], item['height']
            textures.append(dict(offset=at, width=width, height=height, palette=palette.hex(),
                palette_format=item['palette_format'], frames=1, palettes=1, palette_entries=[16],
                levels=[dict(width=width, height=height, offset=0)],
                preview_settings=dict(format='ci4', width=width, height=height, offset=at)))
        if textures:
            first = textures[0]
            found.append(dict(offset=start, size=used, kind='image', media='image', layout=LAYOUT,
                confidence='validated', label='Captured indexed textures · compressed resource',
                digest=hashlib.sha256(image[start:start+used]).hexdigest(), textures=textures,
                texture_count=len(textures), format='ci4', width=first['width'], height=first['height'],
                frames=1, palettes=1,
                preview_settings=dict(source='rom', format='auto', offset=start),
                reason='Complete decoded pixels match a captured graphics task. The palette was captured from RAM; its cartridge source is not identified.'))
    return found


def preview(image, asset, selection):
    start, size = asset.get('offset'), asset.get('size')
    if (type(start) is not int or type(size) is not int or not 0 <= start < start+size <= len(image)
            or hashlib.sha256(image[start:start+size]).hexdigest() != asset.get('digest')):
        raise formats.AssetError('The compressed texture changed. Scan ROM Explorer again.')
    data, used = lz30.decode(memoryview(image)[start:start+size])
    if used != size:
        raise formats.AssetError('The compressed texture bounds changed. Scan ROM Explorer again.')
    textures = asset.get('textures')
    if not isinstance(textures, list) or not textures:
        raise formats.AssetError('The captured textures changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(textures)-1)
    try:
        item = textures[index]
        width, height, offset = item['width'], item['height'], item['offset']
        palette = bytes.fromhex(item['palette'])
        palette_format = item['palette_format']
        if (type(width) is not int or type(height) is not int or type(offset) is not int
                or width <= 0 or width % 2 or height <= 0 or not 128 <= width*height//2 <= 65536
                or not 0 <= offset <= len(data)-width*height//2 or len(palette) != 32
                or palette_format not in ('rgba5551-be', 'ia16')):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise formats.AssetError('The captured texture settings changed. Scan ROM Explorer again.') from None
    pixels = data[offset:offset+width*height//2]
    result = formats.preview(pixels+palette, dict(format='ci4', width=width, height=height, offset=0,
                                                    palette_offset=len(pixels), palette_format=palette_format))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=start, texture=index)
    return result
