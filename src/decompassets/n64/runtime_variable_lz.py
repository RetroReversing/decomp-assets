"""CI4 textures in indexed variable-prefix LZ resources observed in graphics tasks."""
import hashlib
import struct
from collections import defaultdict

from .. import formats

LAYOUT = 'runtime-variable-lz-ci4'
_LIMIT = 4 * 1024 * 1024
_MAX_TOTAL = 64 * 1024 * 1024


def decode(source, expected):
    if not 0 < expected <= _LIMIT:
        return None
    at = distance = length = prefixes = 0
    out = bytearray()
    while len(out) < expected and at < len(source):
        command = source[at]
        at += 1
        if command < 0x80:
            back = (distance << 4 | command & 15)+1
            count = (length << 3)+(command >> 4 & 7)+prefixes+2
            if back > len(out) or count > expected-len(out):
                return None
            for _ in range(count):
                out.append(out[-back])
            distance = length = prefixes = 0
        elif command < 0x90:
            count = (length << 4)+(command & 15)+1
            if count > expected-len(out) or at+count > len(source):
                return None
            out.extend(source[at:at+count])
            at += count
            length = prefixes = 0
        elif command < 0xa0:
            length, distance = command & 3, (command & 12) >> 2
            prefixes += 1
        elif command < 0xc0:
            length = (length << 5)+(command & 31)
            prefixes += 1
        else:
            distance = (distance << 6)+(command & 63)
            prefixes += 1
        if distance > _LIMIT or length > _LIMIT or prefixes > 32:
            return None
    return (bytes(out), at) if len(out) == expected else None


def directories(image, check=lambda: None):
    """Find contiguous indexed records whose first file follows the table."""
    marker = b'\0\0\0\4\0\0\0\4'
    at = image.find(marker)
    while at >= 0:
        check()
        rows = []
        for pos in range(at, min(len(image)-15, at+16*4096), 16):
            kind, size, relative, digest = struct.unpack_from('>4I', image, pos)
            if (kind & 0xf7ffff00 or not 0 < size <= _LIMIT or relative >= len(image)
                    or rows and relative <= rows[-1][2]):
                break
            rows.append((kind, size, relative, digest))
        end = at+16*len(rows)
        base = end-rows[0][2] if rows else -1
        if (len(rows) >= 8 and 0 <= base < end and not base & 0x3ff
                and all(base+row[2] < len(image) for row in rows)):
            yield base, rows
        at = image.find(marker, at+4)


def _observed(ram, task):
    if len(task) != 64:
        return
    words = struct.unpack('>16I', task)
    start, size = words[12] & 0x1fffffff, words[13]
    if words[0] != 1 or start & 7 or not 8 <= size <= 0x40000 or size & 7 or start+size > len(ram):
        return
    palette = None
    for at in range(start, start+size-56, 8):
        command = [struct.unpack_from('>2I', ram, at+i*8) for i in range(7)]
        source = command[0]
        if source[0] >> 24 == 0xb8 or source[0] == 0xdf000000:
            break
        if source[0] == 0xfd100000:
            palette = None
            if (command[1] == (0xe8000000, 0) and command[2][0] >> 24 == 0xf5
                    and command[2][0] & 0x1ff == 0x100 and command[3] == (0xe6000000, 0)
                    and command[4][0] >> 24 == 0xf0 and command[5] == (0xe7000000, 0)
                    and ((command[4][1] >> 14) & 1023)+1 >= 16):
                pointer = source[1] & 0x1fffffff
                if pointer+32 <= len(ram):
                    palette = bytes(ram[pointer:pointer+32])
        if (source[0] >> 24 != 0xfd or (source[0] >> 21 & 7, source[0] >> 19 & 3) != (2, 2)
                or palette is None or len(set(struct.iter_unpack('>H', palette))) < 4
                or command[1][0] >> 24 != 0xf5 or command[2] != (0xe6000000, 0)
                or command[3][0] >> 24 != 0xf3 or command[4] != (0xe7000000, 0)
                or command[5][0] >> 24 != 0xf5 or (command[5][0] >> 21 & 7, command[5][0] >> 19 & 3) != (2, 0)
                or command[6][0] >> 24 != 0xf2 or command[5][1] >> 20 & 15):
            continue
        x0, y0 = command[6][0] >> 12 & 0xfff, command[6][0] & 0xfff
        x1, y1 = command[6][1] >> 12 & 0xfff, command[6][1] & 0xfff
        if x0 or y0 or x1 % 4 or y1 % 4:
            continue
        width, height = x1//4+1, y1//4+1
        pointer = source[1] & 0x1fffffff
        length = (width*height+1)//2
        if (4 <= width <= 512 and not width%2 and 4 <= height <= 512 and pointer+length <= len(ram)
                and (((command[3][1] >> 12) & 0xfff)+1)*2 == length):
            yield pointer, width, height, palette


def regions(image, frames, *, check=lambda: None):
    observations = [(ram, *item) for ram, task in frames for item in _observed(ram, task)]
    if not observations:
        return []
    streams, total = [], 0
    for base, rows in directories(image, check):
        for row, following in zip(rows, rows[1:]):
            kind, size, relative, _ = row
            start, end = base+relative, base+following[2]
            if kind & 0x8000000 or end-start > _LIMIT:
                continue
            result = decode(image[start:end], size)
            if not result or end-start-result[1] > 1:
                continue
            raw = result[0]
            total += len(raw)
            if total > _MAX_TOTAL:
                return []
            streams.append((start, end-start, raw))
    found = {}
    for ram, pointer, width, height, palette in observations:
        check()
        pixels = ram[pointer:pointer+width*height//2]
        if len(set(pixels)) < 4:
            continue
        matches = []
        for start, size, raw in streams:
            pos = raw.find(pixels)
            if pos >= 0:
                matches.append((start, size, raw, pos))
                if raw.find(pixels, pos+1) >= 0:
                    matches.append((start, size, raw, pos+1))
        if len(matches) != 1:
            continue
        start, size, raw, pos = matches[0]
        item = dict(offset=pos, width=width, height=height, palette=palette.hex(),
                    label=f'{width}×{height} CI4 · captured palette', frames=1, palettes=1,
                    levels=[dict(width=width, height=height, offset=0)],
                    preview_settings=dict(format='ci4', width=width, height=height, offset=pos))
        found[start, pos, palette] = (size, raw, item)
    groups = defaultdict(list)
    for (start, _, _), (size, raw, item) in found.items():
        groups[start, size, len(raw), hashlib.sha256(raw).hexdigest()].append(item)
    return [dict(offset=start, size=size, kind='image', media='image', layout=LAYOUT, confidence='validated',
                 label='Runtime-backed compressed textures', textures=items, texture_count=len(items),
                 frames=1, palettes=1, levels=items[0]['levels'], decoded_size=decoded, digest=digest,
                 preview_settings=dict(source='rom', format='auto', offset=start, width=items[0]['width'],
                                       height=items[0]['height'], display_format='ci4'),
                 reason='A submitted graphics task supplies the image dimensions and palette; '
                        'every pixel matches a unique decompressed cartridge resource.')
            for (start, size, decoded, digest), items in groups.items()]


def preview(image, asset, selection):
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    data = decode(image[asset['offset']:asset['offset']+asset['size']], asset['decoded_size'])
    if not data or hashlib.sha256(data[0]).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.')
    raw = data[0]
    width, height, offset = item['width'], item['height'], item['offset']
    try:
        palette = bytes.fromhex(item['palette'])
    except (TypeError, ValueError):
        raise formats.AssetError('The captured palette is invalid. Scan ROM Explorer again.') from None
    length = width*height//2
    if len(palette) != 32 or offset < 0 or offset+length > len(raw):
        raise formats.AssetError('The texture bounds changed. Scan ROM Explorer again.')
    pixels = raw[offset:offset+length]
    result = formats.preview(pixels+palette, dict(format='ci4', width=width, height=height,
                                                  offset=0, palette_offset=len(pixels)))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=asset['offset'], texture=slot)
    return result


def has_resources(image, check=lambda: None):
    """Only request frame observation for an indexed directory with valid streams."""
    for base, rows in directories(image, check):
        valid = 0
        for row, following in zip(rows, rows[1:]):
            kind, size, relative, _ = row
            start, end = base+relative, base+following[2]
            if kind & 0x8000000 or end-start > _LIMIT:
                continue
            result = decode(image[start:end], size)
            if result and end-start-result[1] <= 1:
                valid += 1
                if valid >= 4:
                    return True
    return False
