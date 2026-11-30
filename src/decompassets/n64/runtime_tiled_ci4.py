"""Captured CI4 tile descriptors pointing into paged RNC resources."""
import hashlib
import struct

from .. import formats, rnc

LAYOUT = 'runtime-paged-tiled-ci4'
_MAX_SOURCE = 2*1024*1024
_MAX_EXPANDED = 128*1024*1024


def _capture(raw, ram, *, check=lambda: None):
    """Require the complete pixels and a descriptor for every consecutive tile."""
    if len(raw) < 160 or len(ram) > 0x800000:
        return None
    pixels, palette = raw[:-32], raw[-32:]
    if len(set(pixels)) < 8 or len(set(palette)) < 8:
        return None
    at = ram.find(pixels)
    if at < 0 or at+len(raw) > len(ram) or ram.find(pixels, at+1) >= 0:
        return None
    captured = bytes(ram[at+len(pixels):at+len(raw)])
    if captured[2:] != palette[2:] or captured[:2] not in (palette[:2], b'\0\0'):
        return None
    base, palptr = 0x80000000+at, 0x80000000+at+len(pixels)
    needle = struct.pack('>II', base, palptr)
    visit, found, shapes = 0, -1, set()
    while (found := ram.find(needle, found+1)) >= 0:
        visit += 1
        if visit > 1024:
            return None
        check()
        if found % 4 or found+14 > len(ram):
            continue
        width, height = struct.unpack_from('>IH', ram, found+8)
        if (not 8 <= width <= 1024 or not 2 <= height <= 1024
                or width & (width-1) or height & (height-1)):
            continue
        tile = ((width+1)//2)*height
        if not tile or len(pixels)%tile or not 2 <= len(pixels)//tile <= 256:
            continue
        for index in range(len(pixels)//tile):
            pair = struct.pack('>II', base+index*tile, palptr)
            pos = -1
            while (pos := ram.find(pair, pos+1)) >= 0:
                visit += 1
                if visit > 4096:
                    return None
                if (pos % 4 == 0 and pos+14 <= len(ram)
                        and struct.unpack_from('>IH', ram, pos+8) == (width, height)):
                    break
            if pos < 0:
                break
        else:
            shapes.add((width, height, captured))
    return shapes.pop() if len(shapes) == 1 else None


def _layout(image, start, step):
    if type(start) is not int or start < 0 or start+18 > len(image) or image[start:start+4] != b'RNC\x81':
        return None
    size, packed, count = struct.unpack_from('>IIH', image, start+4)
    if (not 160 <= size <= _MAX_SOURCE or not 0 < packed <= _MAX_SOURCE
            or not 2 <= count <= 2048 or step % 256 or not 1024 <= step <= 32768
            or (size+step-1)//step != count or start+18+2*count+packed > len(image)):
        return None
    block = rnc.chunked(image, start, chunk_bytes=step)
    return block if block and block['end'] <= start+18+2*count+packed else None


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    result, pos, expanded = [], 0, 0
    while (pos := image.find(b'RNC\x81', pos)) >= 0:
        start = pos
        pos += 4
        check()
        if start+18 > len(image):
            continue
        size, packed, count = struct.unpack_from('>IIH', image, start+4)
        if (not 160 <= size <= _MAX_SOURCE or not 0 < packed <= _MAX_SOURCE
                or not 2 <= count <= 2048 or start+18+2*count+packed > len(image)):
            continue
        low = max(1024, (size+count-1)//count)
        high = min(32768, (size-1)//(count-1))
        candidates = []
        for step in range((low+255)//256*256, high+1, 256):
            block = _layout(image, start, step)
            if not block:
                continue
            expanded += size
            if expanded > _MAX_EXPANDED:
                return result
            try:
                raw = rnc.unpack_chunked(image, block, check=check)
            except rnc.RncError:
                continue
            captures = {_capture(raw, ram, check=check) for ram in snapshots}
            captures.discard(None)
            if len(captures) == 1:
                candidates.append((step, block, raw, captures.pop()))
        if len(candidates) != 1:
            continue
        step, block, raw, (width, height, palette) = candidates[0]
        tile = ((width+1)//2)*height
        textures = [dict(name=f'Tile {i+1}', width=width, height=height, frames=1, palettes=1,
                         palette_entries=[16], levels=[dict(width=width, height=height, offset=0)],
                         preview_settings=dict(format='ci4', width=width, height=height, offset=i*tile))
                    for i in range((len(raw)-32)//tile)]
        end = block['end']
        result.append(dict(offset=start, size=end-start, kind='image', media='image', layout=LAYOUT,
            label='Captured tiled indexed image', confidence='inferred', width=width, height=height,
            format='ci4', frames=1, palettes=1, textures=textures, texture_count=len(textures),
            step=step, decoded_size=len(raw), source_digest=hashlib.sha256(image[start:end]).hexdigest(),
            decoded_digest=hashlib.sha256(raw).hexdigest(), palette=palette.hex(),
            reason='Complete decoded pixels and per-tile dimensions match captured runtime descriptors. '
                   'CI4 and the RGBA5551 palette interpretation are inferred; the preview uses the captured palette.',
            preview_settings=dict(source='rom', format='auto', offset=start)))
    return result


def preview(image, asset, selection):
    try:
        start, size, step = asset['offset'], asset['size'], asset['step']
        if (type(size) is not int or size <= 0 or start < 0 or size > len(image)-start
                or hashlib.sha256(image[start:start+size]).hexdigest() != asset['source_digest']):
            raise ValueError
        block = _layout(image, start, step)
        if not block or block['end'] != start+size:
            raise ValueError
        raw = rnc.unpack_chunked(image, block)
        palette = bytes.fromhex(asset['palette'])
        width, height = asset['width'], asset['height']
        if (len(raw) != asset['decoded_size'] or hashlib.sha256(raw).hexdigest() != asset['decoded_digest']
                or len(palette) != 32 or palette[2:] != raw[-30:] or palette[:2] not in (raw[-32:-30], b'\0\0')
                or type(width) is not int or type(height) is not int or not 8 <= width <= 1024
                or not 2 <= height <= 1024 or width & (width-1) or height & (height-1)):
            raise ValueError
        tile = ((width+1)//2)*height
        count = (len(raw)-32)//tile
        if (len(raw)-32)%tile or count != len(asset['textures']) or not 2 <= count <= 256:
            raise ValueError
        index = formats.integer(selection.get('texture', 0), 'Texture', 0, count-1)
        for key in ('frame', 'palette', 'mip'):
            formats.integer(selection.get(key, 0), key.capitalize(), 0, 0)
    except (KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The captured tiled image changed. Scan ROM Explorer again.') from None
    result = formats.preview(raw[index*tile:(index+1)*tile]+palette,
        dict(format='ci4', width=width, height=height, offset=0, palette_offset=tile,
             palette_format='rgba5551-be'))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(asset['preview_settings'], texture=index)
    return result
