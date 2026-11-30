"""Captured CI4 textures and adjacent palettes in checked RNC resources."""
import hashlib
import struct
from collections import defaultdict

from .. import formats, rnc
from . import runtime_task_textures

LAYOUT = 'runtime-rnc-task-ci4'
_MAX_BLOCK = 2 * 1024 * 1024
_MAX_EXPANDED = 256 * 1024 * 1024
_MAX_CAPTURES = 512
_MAX_MATCHES = 16
_MAX_CAPTURE_BYTES = 64 * 1024 * 1024


def observations(snapshots, *, check=lambda: None):
    """Keep only complete task-drawn tiles with an adjacent full palette."""
    result = set()
    total = 0
    for pixels, palette, item in runtime_task_textures.observations(snapshots, check=check):
        if (item.get('fmt') != 'ci4' or item.get('swapped') or not palette or len(palette) != 32
                or item.get('palette_space') != item.get('space')
                or item.get('palette_address') != item.get('address') + len(pixels)
                or not 8 <= item['width'] <= 1024 or not 2 <= item['height'] <= 512
                or len(pixels) != ((item['width']+1)//2)*item['height']
                or len(set(pixels)) < 4 or len(set(palette)) < 4):
            continue
        candidate = (pixels, palette, item['width'], item['height'], item.get('palette_format', 'rgba5551-be'))
        if candidate not in result:
            total += len(pixels) + len(palette)
            if len(result) >= _MAX_CAPTURES or total > _MAX_CAPTURE_BYTES:
                return []
            result.add(candidate)
    return sorted(result)


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    captures = observations(snapshots, check=check)
    if not captures:
        return []
    matches = [[] for _ in captures]
    pos = expanded = 0
    while (pos := image.find(b'RNC\x01', pos)) >= 0:
        check()
        start = pos
        pos += 4
        if start+18 > len(image):
            continue
        size, packed = struct.unpack_from('>II', image, start+4)
        if not 0 < size <= _MAX_BLOCK or not 0 < packed <= _MAX_BLOCK or start+18+packed > len(image):
            continue
        expanded += size
        if expanded > _MAX_EXPANDED:
            return []
        try:
            raw, used = rnc.unpack_at(image, start, max_output=_MAX_BLOCK, max_packed=_MAX_BLOCK)
        except rnc.RncError:
            continue
        if start % 0x10000 < 16:
            progress(dict(phase='Checking captured indexed textures', done=start, total=len(image)))
        for i, (pixels, palette, width, height, palette_format) in enumerate(captures):
            if matches[i] is None:
                continue
            offset = -1
            while (offset := raw.find(pixels+palette, offset+1)) >= 0:
                matches[i].append((start, used, offset, width, height, palette_format))
                if len(matches[i]) > _MAX_MATCHES:
                    matches[i] = None
                    break
    grouped = defaultdict(list)
    for found in matches:
        if not found:
            continue
        candidates = [dict(offset=start, decoded_offset=offset) for start, _, offset, _, _, _ in found]
        seen = set()
        for start, used, offset, width, height, palette_format in found:
            if (start, used) in seen:
                continue
            seen.add((start, used))
            grouped[start, used].append(dict(offset=offset, width=width, height=height,
                palette_offset=offset+((width+1)//2)*height, palette_format=palette_format,
                frames=1, palettes=1, palette_entries=[16], source_candidates=candidates,
                levels=[dict(width=width, height=height, offset=0)],
                preview_settings=dict(format='ci4', width=width, height=height, offset=offset,
                                      palette_offset=offset+((width+1)//2)*height, palette_format=palette_format)))
    result = []
    for (start, size), textures in sorted(grouped.items()):
        first = textures[0]
        result.append(dict(offset=start, size=size, kind='image', media='image', layout=LAYOUT,
                           label='Captured CI4 textures · RNC resource', confidence='validated',
                           digest=hashlib.sha256(image[start:start+size]).hexdigest(), textures=textures,
                           texture_count=len(textures), format='ci4', width=first['width'], height=first['height'],
                           frames=1, palettes=1, preview_settings=dict(source='rom', format='auto', offset=start),
                           reason='Complete captured pixels and adjacent palette match a checksum-validated RNC resource.'))
    return result


def preview(image, asset, selection):
    try:
        start, size = asset['offset'], asset['size']
        if (type(start) is not int or type(size) is not int or not 0 < size <= _MAX_BLOCK+18
                or not 0 <= start < start+size <= len(image)
                or hashlib.sha256(image[start:start+size]).hexdigest() != asset['digest']):
            raise ValueError
        raw, used = rnc.unpack_at(image, start, max_output=_MAX_BLOCK, max_packed=_MAX_BLOCK)
        if used != size:
            raise ValueError
        index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
        item = asset['textures'][index]
        width, height, offset, palette = (item[k] for k in ('width', 'height', 'offset', 'palette_offset'))
        n = ((width+1)//2)*height
        if (any(type(x) is not int for x in (width, height, offset, palette))
                or not 8 <= width <= 1024 or not 2 <= height <= 512
                or not 0 <= offset <= len(raw)-n or palette != offset+n or palette+32 > len(raw)
                or item['palette_format'] not in ('rgba5551-be', 'ia16')):
            raise ValueError
    except (KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The compressed texture changed. Scan ROM Explorer again.') from None
    result = formats.preview(raw, dict(format='ci4', width=width, height=height, offset=offset,
                                       palette_offset=palette, palette_format=item['palette_format']))
    result['details']['note'] = ('The captured texture matches multiple RNC locations; its source is unknown.'
                                 if len(item['source_candidates']) > 1 else asset['reason'])
    result['settings'] = dict(source='rom', format='auto', offset=start, texture=index)
    return result
