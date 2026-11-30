"""Inferred grayscale sprite sequences in paged RNC resources."""
import hashlib
import struct

from .. import formats, rnc
from . import runtime_tiled_ci4

LAYOUT = 'paged-grayscale-animation'
_MAX_SOURCE = 256*1024
_MAX_EXPANDED = 32*1024*1024
_REASON = ('Grayscale palette and repeated contiguous silhouettes support inferred CI4 frame dimensions. '
           'Palette 1 preserves stored colors; palette 2 makes the color key transparent. '
           'The original transparency and frame timing are not established.')


def infer(raw, *, check=lambda: None):
    """Require a unique row stride and uniquely separated nonempty silhouettes."""
    if not 32+1024 <= len(raw) <= _MAX_SOURCE:
        return None
    palette = struct.unpack('>16H', raw[-32:])
    rgb = [((v >> 11) & 31, (v >> 6) & 31, (v >> 1) & 31) for v in palette]
    if (any(not value & 1 for value in palette) or max(rgb[0])-min(rgb[0]) < 20
            or any(max(c)-min(c) > 1 for c in rgb[1:])
            or len({sum(c) for c in rgb[1:]}) < 12
            or any(sum(a) >= sum(b) for a, b in zip(rgb[1:-1], rgb[2:]))):
        return None
    data = raw[:-32]
    pixels = [value for byte in data for value in (byte >> 4, byte & 15)]
    if not len(pixels)//5 < pixels.count(0) < len(pixels)*19//20:
        return None
    scores = []
    for width in range(16, 257, 8):
        check()
        if len(pixels) % width:
            continue
        height = len(pixels)//width
        if not 64 <= height <= 4096:
            continue
        delta = sum(abs(a-b) for a, b in zip(pixels, pixels[width:]))
        scores.append((delta/(len(pixels)-width), width))
    scores.sort()
    if len(scores) < 2 or scores[0][0] > 2 or scores[1][0] < scores[0][0]*1.25+0.05:
        return None
    width = scores[0][1]
    rows = [sum(value != 0 for value in pixels[at:at+width]) for at in range(0, len(pixels), width)]
    candidates = []
    for height in range(16, 257):
        if len(rows)%height or not 4 <= len(rows)//height <= 32:
            continue
        groups = [rows[at:at+height] for at in range(0, len(rows), height)]
        if sum(group[0]+group[-1] for group in groups) > len(groups)*width//10:
            continue
        for group in groups:
            active = [i for i, count in enumerate(group) if count]
            if not active or sum(group) < width*height//20:
                break
            gap = 0
            for count in group[active[0]:active[-1]+1]:
                gap = 0 if count else gap+1
                if gap > 5:
                    break
            if gap > 5:
                break
        else:
            size = width*height//2
            if len({hashlib.sha256(data[i:i+size]).digest() for i in range(0, len(data), size)}) >= 4:
                candidates.append((width, height, len(groups)))
    return candidates[0] if len(candidates) == 1 else None


def regions(image, *, check=lambda: None, progress=lambda _: None, **_kwargs):
    result, pos, expanded = [], 0, 0
    while (pos := image.find(b'RNC\x81', pos)) >= 0:
        start = pos
        pos += 4
        check()
        if start+18 > len(image):
            continue
        size, packed, count = struct.unpack_from('>IIH', image, start+4)
        if not 1056 <= size <= _MAX_SOURCE or not 0 < packed <= _MAX_SOURCE or not 2 <= count <= 256:
            continue
        low = max(1024, (size+count-1)//count)
        high = min(32768, (size-1)//(count-1))
        candidates = []
        for step in range((low+255)//256*256, high+1, 256):
            block = runtime_tiled_ci4._layout(image, start, step)
            if not block:
                continue
            expanded += size
            if expanded > _MAX_EXPANDED:
                return result
            try:
                raw = rnc.unpack_chunked(image, block, check=check)
            except rnc.RncError:
                continue
            info = infer(raw, check=check)
            if info:
                candidates.append((step, block, raw, info))
        if len(candidates) != 1:
            continue
        step, block, raw, (width, height, frames) = candidates[0]
        end = block['end']
        result.append(dict(offset=start, size=end-start, kind='image', media='image', layout=LAYOUT,
            label='Inferred grayscale sprite animation', confidence='inferred', format='ci4', width=width,
            height=height, frames=frames, palettes=2, palette_entries=[16,16], step=step, decoded_size=len(raw),
            source_digest=hashlib.sha256(image[start:end]).hexdigest(), decoded_digest=hashlib.sha256(raw).hexdigest(),
            reason=_REASON, preview_settings=dict(source='rom', format='auto', offset=start,
                                                 width=width, height=height,
                                                 display_format='Inferred CI4 animation')))
    return result


def preview(image, asset, selection):
    try:
        start, size = asset['offset'], asset['size']
        if (type(start) is not int or type(size) is not int or start < 0 or not 0 < size <= len(image)-start
                or hashlib.sha256(image[start:start+size]).hexdigest() != asset['source_digest']):
            raise ValueError
        block = runtime_tiled_ci4._layout(image, start, asset['step'])
        if not block or block['end'] != start+size:
            raise ValueError
        raw = rnc.unpack_chunked(image, block)
        info = infer(raw)
        if (len(raw) != asset['decoded_size'] or hashlib.sha256(raw).hexdigest() != asset['decoded_digest']
                or info != (asset['width'], asset['height'], asset['frames'])):
            raise ValueError
        frame = formats.integer(selection.get('frame', 0), 'Frame', 0, asset['frames']-1)
        palette_choice = formats.integer(selection.get('palette', 0), 'Palette', 0, 1)
        formats.integer(selection.get('mip', 0), 'Mip level', 0, 0)
        size = asset['width']*asset['height']//2
        palette = bytearray(raw[-32:])
        if palette_choice:
            palette[1] &= 0xfe
        data = raw[frame*size:(frame+1)*size]+palette
    except (KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The inferred animation changed. Scan ROM Explorer again.') from None
    result = formats.preview(data, dict(format='ci4', width=asset['width'], height=asset['height'], offset=0,
                                        palette_offset=size, palette_format='rgba5551-be'))
    result['details'].update(frame=frame, frames=asset['frames'], palette=palette_choice, note=_REASON)
    result['settings'] = dict(asset['preview_settings'], frame=frame, palette=palette_choice)
    return result
