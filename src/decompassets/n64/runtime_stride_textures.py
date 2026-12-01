"""Indexed textures corroborated by a captured graphics command stream."""
import hashlib
import struct
from collections import defaultdict, deque
from itertools import chain, islice

from .. import formats
from . import stride_rle

LAYOUT = 'runtime-stride-ci8'


def _commands(data):
    at = 0
    while at+8 <= len(data):
        first = struct.unpack_from('>I', data, at)[0]
        op = first >> 24 & 63
        size = 8+(16 if op & 4 else 0)+(16 if op & 2 else 0)+(4 if op & 1 else 0) if 8 <= op <= 15 else 4 if op in (36, 37) else 2
        if at+4*size > len(data):
            break
        yield struct.unpack_from(f'>{size}I', data, at)
        at += 4*size


def _windows(data):
    commands = iter(_commands(data))
    window = deque(islice(commands, 7))
    while len(window) == 7:
        yield tuple(window)
        window.popleft()
        try:
            window.append(next(commands))
        except StopIteration:
            break


def _observed(ram, commands, *, check=lambda: None):
    """Read a CI8 tile only after a complete 256-color palette load."""
    palette = None
    valid_tlut_at = -1
    mode = None
    for i, group in enumerate(_windows(commands)):
        if i % 4096 == 0:
            check()
        source = group[0]
        if len(source) == 2 and source[0] >> 24 == 0xef:
            mode = (source[0] >> 14) & 3
        if len(source) == 2 and source[0] >> 24 == 0xf0 and i != valid_tlut_at:
            palette = None  # an unsupported palette load replaces the prior one
        if len(source) != 2 or source[0] >> 24 != 0xfd:
            continue
        if any(len(c) != 2 for c in group):
            continue
        if source[0] == 0xfd100000:
            palette = None
            if (group[1] == (0xe8000000, 0) and group[2][0] == 0xf5000100
                    and group[3] == (0xe6000000, 0) and group[4][0] >> 24 == 0xf0
                    and ((group[4][1] >> 14) & 1023)+1 == 256
                    and group[2][1] >> 24 == group[4][1] >> 24 and group[5] == (0xe7000000, 0)):
                pointer = source[1] & 0x1fffffff
                palette = bytes(ram[pointer:pointer+512]) if pointer+512 <= len(ram) else None
                valid_tlut_at = i+4
            continue
        if ((source[0] >> 21 & 7, source[0] >> 19 & 3) != (2, 2) or palette is None
                or mode not in (2, 3) or len(set(struct.iter_unpack('>H', palette))) < 4
                or group[1][0] >> 24 != 0xf5 or (group[1][0] >> 21 & 7, group[1][0] >> 19 & 3) != (2, 2)
                or group[2] != (0xe6000000, 0) or group[1][1] >> 24 != group[3][1] >> 24
                or group[3][0] >> 24 != 0xf3 or group[4] != (0xe7000000, 0)
                or group[5][0] >> 24 != 0xf5 or (group[5][0] >> 21 & 7, group[5][0] >> 19 & 3) != (2, 1)
                or group[6][0] != 0xf2000000 or group[6][1] & 0x003003
                or group[5][1] >> 24 != group[6][1] >> 24):
            continue
        width, height = ((group[6][1] >> 14) & 1023)+1, ((group[6][1] >> 2) & 1023)+1
        length = width*height
        pointer = source[1] & 0x1fffffff
        if (not 4 <= width <= 512 or not 4 <= height <= 512 or width % 8
                or (group[5][0] >> 9 & 511)*8 != width
                or (((group[3][1] >> 12) & 0xfff)+1)*2 != length or pointer+length > len(ram)):
            continue
        pixels = bytes(ram[pointer:pointer+length])
        if len(set(pixels)) >= 4:
            yield pixels, palette, width, height, 'rgba5551-be' if mode == 2 else 'ia16'


def regions(image, captures, *, context=None, check=lambda: None):
    """Match complete observed pixels to one loader-backed decompressed resource."""
    observed = (item for ram, commands in captures for item in _observed(ram, commands, check=check))
    first = next(observed, None)
    if first is None:
        return []
    resources = stride_rle.resources(image, context=context, check=check)
    found = {}
    for pixels, palette, width, height, palette_format in chain((first,), observed):
        check()
        matches = []
        for start, size, raw in resources:
            at = raw.find(pixels)
            if at >= 0:
                matches.append((start, size, raw, at))
                if raw.find(pixels, at+1) >= 0:
                    matches.append((start, size, raw, at+1))
        if len(matches) != 1:
            continue
        start, size, raw, offset = matches[0]
        found[start, offset, width, height, palette, palette_format] = (size, raw, dict(offset=offset, width=width, height=height,
                                                        palette=palette.hex(), palette_format=palette_format,
                                                        label=f'{width}×{height} CI8',
                                                        frames=1, palettes=1,
                                                        levels=[dict(width=width, height=height, offset=0)],
                                                        preview_settings=dict(format='ci8', width=width, height=height,
                                                                              offset=offset, palette_format=palette_format)))
    groups = defaultdict(list)
    for (start, _, _, _, _, _), (size, raw, item) in found.items():
        groups[start, size, len(raw), hashlib.sha256(raw).hexdigest()].append(item)
    return [dict(offset=start, size=size, kind='image', media='image', layout=LAYOUT, confidence='validated',
                 label='Runtime-backed compressed textures', textures=items, texture_count=len(items),
                 decoded_size=decoded, digest=digest, frames=1, palettes=1, levels=items[0]['levels'],
                 preview_settings=dict(source='rom', format='auto', offset=start, width=items[0]['width'],
                                       height=items[0]['height'], display_format='ci8'),
                 reason='A replayed graphics task supplies the dimensions and palette; all pixels match a unique decoded resource.')
            for (start, size, decoded, digest), items in groups.items()]


def preview(image, asset, selection):
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    decoded = stride_rle.decode(image[asset['offset']:asset['offset']+asset['size']])
    if not decoded or len(decoded[0]) != asset['decoded_size'] or hashlib.sha256(decoded[0]).hexdigest() != asset['digest']:
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.')
    try:
        palette = bytes.fromhex(item['palette'])
    except (TypeError, ValueError):
        raise formats.AssetError('The captured palette is invalid. Scan ROM Explorer again.') from None
    offset, width, height = item['offset'], item['width'], item['height']
    length = width*height
    if len(palette) != 512 or offset < 0 or offset+length > len(decoded[0]):
        raise formats.AssetError('The texture bounds changed. Scan ROM Explorer again.')
    pixels = decoded[0][offset:offset+length]
    result = formats.preview(pixels+palette, dict(format='ci8', width=width, height=height,
                                                  offset=0, palette_offset=len(pixels),
                                                  palette_format=item.get('palette_format', 'rgba5551-be')))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=asset['offset'], texture=slot)
    return result


def has_resources(image, *, context=None, check=lambda: None):
    """Request command capture only for a loader-backed compressed directory."""
    return bool(stride_rle.resources(image, context=context, check=check))
