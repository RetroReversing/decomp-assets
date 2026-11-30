"""Task-reached indexed textures in variable-sized chunked RNC resources."""
import hashlib
import struct
from collections import defaultdict

from .. import formats, rnc
from . import runtime_rnc_task_ci4

LAYOUT = 'runtime-variable-rnc-textures'
_MAX_STREAM = 8 * 1024 * 1024
_MAX_EXPANDED = 128 * 1024 * 1024


def layout(image, at):
    """Infer a unique 256-byte-aligned chunk size from the stored chunk count."""
    if image[at:at+4] != b'RNC\x81' or at+18 > len(image):
        return None
    size, packed, count = struct.unpack_from('>IIH', image, at+4)
    if not 0 < size <= _MAX_STREAM or not 0 < packed <= len(image)-at-18 or count < 2:
        return None
    low = max(rnc.CHUNK_BYTES, (size+count-1)//count)
    high = min(32768, (size-1)//(count-1))
    candidates = list(range((low+255)//256*256, high+1, 256))
    if len(candidates) != 1 or candidates[0] == rnc.CHUNK_BYTES:
        return None
    result = rnc.chunked(image, at, chunk_bytes=candidates[0])
    return result if result and len(result['chunks']) == count else None


def _record(raw, pixel, pixels, palette):
    """The resource records two bounded members: pixel bytes and a palette."""
    n = len(pixels)
    if pixel < 24 or pixel+n+40 > len(raw):
        return False
    return (struct.unpack_from('>6I', raw, pixel-24) == (2, 16, n+24, n+64, n, 1)
            and raw[pixel:pixel+n] == pixels and struct.unpack_from('>2I', raw, pixel+n) == (32, 1)
            and raw[pixel+n+8:pixel+n+40] == palette)


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    captures = runtime_rnc_task_ci4.observations(snapshots, check=check)
    if not captures:
        return []
    result, expanded, pos = [], 0, 0
    while (pos := image.find(b'RNC\x81', pos)) >= 0:
        check()
        start = pos
        pos += 4
        block = layout(image, start)
        if not block:
            continue
        expanded += block['size']
        if expanded > _MAX_EXPANDED:
            break
        try:
            raw = rnc.unpack_chunked(image, block, check=check)
        except rnc.RncError:
            continue
        grouped = defaultdict(list)
        for pixels, palette, width, height, palette_format in captures:
            check()
            if palette_format not in ('rgba5551-be', 'ia16'):
                continue
            offset = raw.find(pixels)
            if offset < 0 or raw.find(pixels, offset+1) >= 0 or not _record(raw, offset, pixels, palette):
                continue
            index = offset // block['chunk_bytes']
            grouped[index].append(dict(width=width, height=height, offset=offset, palette_offset=offset+len(pixels)+8,
                palette_format=palette_format, frames=1, palettes=1, palette_entries=[16],
                digest=hashlib.sha256(pixels+palette).hexdigest(),
                levels=[dict(width=width, height=height, offset=0)],
                preview_settings=dict(format='ci4', width=width, height=height, offset=offset,
                                      palette_offset=offset+len(pixels)+8, palette_format=palette_format)))
        if grouped:
            end = block['end']
            digest = hashlib.sha256(image[start:end]).hexdigest()
            for index, textures in sorted(grouped.items()):
                first = textures[0]
                chunk, packed = block['chunks'][index]
                result.append(dict(offset=chunk, size=packed+(packed & 1), stream=start, stream_size=end-start,
                kind='image', media='image', layout=LAYOUT,
                label='Captured CI4 textures · chunked RNC resource', confidence='validated',
                digest=digest, textures=textures, texture_count=len(textures),
                format='ci4', width=first['width'], height=first['height'], frames=1, palettes=1,
                preview_settings=dict(source='rom', format='auto', offset=chunk),
                reason=('The complete captured pixels and palette match a bounded record in a chunked RNC resource.')))
    return result


def preview(image, asset, selection):
    try:
        start, size = asset['stream'], asset['stream_size']
        if (type(start) is not int or type(size) is not int or not 0 < size <= len(image)-start
                or start < 0 or hashlib.sha256(image[start:start+size]).hexdigest() != asset['digest']):
            raise ValueError
        block = layout(image, start)
        if not block or block['end'] != start+size:
            raise ValueError
        index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
        item = asset['textures'][index]
        width, height, offset, pal = (item[k] for k in ('width', 'height', 'offset', 'palette_offset'))
        if (any(type(x) is not int for x in (width, height, offset, pal))
                or not 8 <= width <= 1024 or not 2 <= height <= 512
                or pal != offset+((width+1)//2)*height+8 or offset < 24 or pal+32 > block['size']
                or item['palette_format'] not in ('rgba5551-be', 'ia16')):
            raise ValueError
        chunk, packed = block['chunks'][offset // block['chunk_bytes']]
        if asset['offset'] != chunk or asset['size'] != packed+(packed & 1):
            raise ValueError
        record = rnc.unpack_chunked(image, block, offset-24, pal+32)
        pixels, palette = record[24:pal-offset+24-8], record[-32:]
        if not _record(record, 24, pixels, palette) or hashlib.sha256(pixels+palette).hexdigest() != item['digest']:
            raise ValueError
    except (IndexError, KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The compressed texture changed. Scan ROM Explorer again.') from None
    result = formats.preview(pixels+palette, dict(format='ci4', width=width, height=height, offset=0,
        palette_offset=len(pixels), palette_format=item['palette_format']))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=asset['offset'], texture=index)
    return result
