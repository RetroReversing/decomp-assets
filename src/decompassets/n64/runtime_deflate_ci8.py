"""CI8 images established by submitted tasks and bounded raw DEFLATE resources."""
import hashlib
import struct
import zlib
from collections import defaultdict

from .. import formats

LAYOUT = 'runtime-deflate-ci8'
_MAX_RAW = 1024 * 1024
_MAX_TOTAL = 64 * 1024 * 1024


def streams(image, check=lambda: None):
    """Validate an aligned type/24-bit-size wrapper and a complete raw stream."""
    total = 0
    for at in range(0, len(image)-8, 4):
        if not at & 0xffff:
            check()
        if image[at] != 0x12:
            continue
        size = int.from_bytes(image[at+1:at+4], 'big')
        if not 256 <= size <= _MAX_RAW:
            continue
        data = image[at+4:at+4+min(size+65536, _MAX_RAW)]
        try:
            decoder = zlib.decompressobj(-15)
            raw = decoder.decompress(data, size+1)
        except zlib.error:
            continue
        if not decoder.eof or len(raw) != size:
            continue
        total += size
        if total > _MAX_TOTAL:
            return
        yield at, 4+len(data)-len(decoder.unused_data), raw


def has_resources(image, check=lambda: None):
    return sum(1 for _ in streams(image, check)) >= 4


def _observed(ram, task):
    if len(task) != 64:
        return
    words = struct.unpack('>16I', task)
    start, size = words[12] & 0x1fffffff, words[13]
    if words[0] != 1 or start & 7 or not 8 <= size <= 0x40000 or size & 7 or start+size > len(ram):
        return
    groups = defaultdict(list)
    palette = None
    for at in range(start, start+size-64, 8):
        command = [struct.unpack_from('>2I', ram, at+i*8) for i in range(8)]
        source = command[0]
        if source[0] >> 24 == 0xb8 or source[0] == 0x06010000:
            break
        if source[0] == 0xfd100000:
            palette = None
        if (source[0] == 0xfd100000 and command[1] == (0xe8000000, 0)
                and command[2][0] >> 24 == 0xf5 and command[2][0] & 0x1ff == 0x100
                and (command[2][1] >> 24 & 7) == (command[4][1] >> 24 & 7)
                and command[3] == (0xe6000000, 0)
                and command[4][0] >> 24 == 0xf0 and command[5] == (0xe7000000, 0)
                and ((command[4][1] >> 14) & 1023)+1 >= 256):
            pointer = source[1] & 0x1fffffff
            palette = bytes(ram[pointer:pointer+512]) if pointer+512 <= len(ram) else None
        if (source[0] >> 24 != 0xfd or (source[0] >> 21 & 7, source[0] >> 19 & 3) != (2, 1)
                or palette is None or len(set(struct.iter_unpack('>H', palette))) < 4
                or command[1][0] >> 24 != 0xf5 or command[2] != (0xe6000000, 0)
                or command[3][0] >> 24 != 0xf4 or command[4] != (0xe7000000, 0)
                or command[5][0] >> 24 != 0xf5 or command[6][0] >> 24 != 0xf2
                or command[7][0] >> 24 not in (0xe4, 0xe5)):
            continue
        width = (source[0] & 0xfff)+1
        pointer = source[1] & 0x1fffffff
        x0, y0 = (command[3][0] >> 12 & 0xfff)//4, (command[3][0] & 0xfff)//4
        x1, y1 = (command[3][1] >> 12 & 0xfff)//4, (command[3][1] & 0xfff)//4
        if 4 <= width <= 512 and x0 < x1 <= width and y0 < y1 <= 512:
            groups[pointer, width, palette].append((x0, y0, x1, y1))
    for (pointer, width, colors), tiles in groups.items():
        height = max(t[3] for t in tiles)
        if height < 4 or pointer+width*height > len(ram):
            continue
        # Every row of the rectangle must be covered by submitted loads.
        for y in range(height):
            intervals = sorted((x0, x1) for x0, y0, x1, y1 in tiles if y0 <= y < y1)
            right = 0
            for left, end in intervals:
                if left > right:
                    break
                right = max(right, end)
            if right < width:
                break
        else:
            yield pointer, width, height, colors


def regions(image, frames, *, check=lambda: None):
    observations = [(ram, *item) for ram, task in frames for item in _observed(ram, task)]
    if not observations:
        return []
    resources = list(streams(image, check))
    found = {}
    for ram, pointer, width, height, palette in observations:
        check()
        pixels = ram[pointer:pointer+width*height]
        if len(set(pixels)) < 4:
            continue
        matches = []
        for start, size, raw in resources:
            offset = raw.find(pixels)
            if offset >= 0:
                matches.append((start, size, raw, offset))
                if raw.find(pixels, offset+1) >= 0:
                    matches.append((start, size, raw, offset+1))
        if len(matches) != 1:
            continue
        start, size, raw, offset = matches[0]
        key = start, offset, palette
        found[key] = (size, raw, dict(offset=offset, width=width, height=height, palette=palette.hex(),
                                      label=f'{width}×{height} CI8 · captured palette', frames=1, palettes=1,
                                      levels=[dict(width=width, height=height, offset=0)],
                                      preview_settings=dict(format='ci8', width=width, height=height, offset=offset)))
    groups = defaultdict(list)
    for (start, _, _), (size, raw, item) in found.items():
        groups[start, size, hashlib.sha256(raw).hexdigest()].append(item)
    return [dict(offset=start, size=size, kind='image', media='image', layout=LAYOUT, confidence='validated',
                 label='Runtime-backed compressed textures', textures=items, texture_count=len(items),
                 frames=1, palettes=1, levels=items[0]['levels'], digest=digest,
                 preview_settings=dict(source='rom', format='auto', offset=start, width=items[0]['width'],
                                       height=items[0]['height'], display_format='ci8'),
                 reason='A submitted graphics task covers this image area and supplies its palette; '
                        'all pixels match a unique decompressed cartridge resource.')
            for (start, size, digest), items in groups.items()]


def preview(image, asset, selection):
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    packed = image[asset['offset']:asset['offset']+asset['size']]
    try:
        decoder = zlib.decompressobj(-15)
        raw = decoder.decompress(packed[4:], _MAX_RAW+1)
    except zlib.error:
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.') from None
    if (len(packed) < 4 or packed[0] != 0x12 or not decoder.eof
            or len(raw) != int.from_bytes(packed[1:4], 'big')
            or hashlib.sha256(raw).hexdigest() != asset.get('digest')):
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.')
    width, height, offset = item['width'], item['height'], item['offset']
    try:
        palette = bytes.fromhex(item['palette'])
    except (TypeError, ValueError):
        raise formats.AssetError('The captured palette is invalid. Scan ROM Explorer again.') from None
    if len(palette) != 512 or offset < 0 or offset+width*height > len(raw):
        raise formats.AssetError('The texture bounds changed. Scan ROM Explorer again.')
    pixels = raw[offset:offset+width*height]
    result = formats.preview(pixels+palette, dict(format='ci8', width=width, height=height,
                                                  offset=0, palette_offset=len(pixels)))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=asset['offset'], texture=slot)
    return result
