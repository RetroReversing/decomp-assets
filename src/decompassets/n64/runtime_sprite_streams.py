"""Indexed sprites in bounded LZ banks, verified against captured tile loads."""
import hashlib
import re
import struct
from collections import defaultdict

from .. import formats
from .runtime_full_tiled import _COMMAND, _LOAD

LAYOUT = 'runtime-indexed-sprite-stream'
MAX_BANKS = 128
MAX_SPRITES = 4096
MAX_OUTPUT = 1024 * 1024
MAX_PACKED = 2 * 1024 * 1024
MAX_EXPANDED = 128 * 1024 * 1024
MAX_INFERRED = 4096


def unpack(data, expected):
    """Decode an end-marked backwards-copy stream, rejecting invalid references."""
    if not 0 < expected <= MAX_OUTPUT:
        return None
    at = flags = 0
    output = bytearray()
    try:
        while len(output) <= expected:
            flags >>= 1
            if not flags & 0xff00:
                flags = data[at] | 0xff00
                at += 1
            if not flags & 1:
                output.append(data[at])
                at += 1
                continue
            token = data[at]
            at += 1
            if token >= 0x60:
                distance, length = 256-token, 2
            else:
                distance = ((token & 15) << 8) | data[at]
                at += 1
                if not distance:
                    return bytes(output) if len(output) == expected and at == len(data) else None
                length = token >> 4
                if length == 5:
                    length = data[at] + 8
                    at += 1
                else:
                    length += 3
            if distance > len(output) or len(output) + length > expected:
                return None
            for _ in range(length):
                output.append(output[-distance])
    except IndexError:
        return None
    return None


def banks(image, check=lambda: None, *, detailed=False):
    """Validate the two directories and every group extent before decoding."""
    count = 0
    for match in re.finditer(b'\x00\x19\x00\x02', image):
        check()
        start = match.start()-8
        if start < 0 or start % 4 or image[start:start+4] != bytes(4):
            continue
        sprites, groups = struct.unpack_from('>HH', image, start+4)
        if not 1 <= groups <= sprites <= MAX_SPRITES:
            continue
        group_table = start+12
        entries = group_table+groups*8+12
        end = entries+sprites*24
        data_start = end+40
        if data_start > len(image) or image[group_table+groups*8:entries] != bytes(12):
            continue
        if image[end:end+24] != bytes(24) or image[end+24:end+30] != b'\xff'*6 or image[end+30:data_start] != bytes(10):
            continue
        directory = list(struct.iter_unpack('>II',image[group_table:group_table+groups*8]))
        if not directory or directory[0][0] != 0:
            continue
        if any(size == 0 or offset+size > len(image)-data_start or
               (i and offset != directory[i-1][0]+directory[i-1][1])
               for i,(offset,size) in enumerate(directory)):
            continue
        rows = []
        group = -1
        cursor = 0
        valid = True
        for i in range(sprites):
            rel, size, _x, _y, width, height, palette, colors, _flags, codec = struct.unpack_from(
                '>IIhhHHIHBB',image,entries+i*24)
            if rel == 0:
                if group >= 0 and cursor != directory[group][1]:
                    valid = False
                    break
                group += 1
                cursor = 0
            if (group >= groups or rel != cursor or not 0 < size <= min(MAX_PACKED,directory[group][1]-rel)
                    or not 1 <= width <= 1024 or not 1 <= height <= 1024 or not 1 <= colors <= 256
                    or palette >> 16 > 1 or codec not in (5,7,9)):
                valid = False
                break
            cursor += size
            if codec == 9 and colors > 16 and width*height <= MAX_OUTPUT:
                row = (data_start+directory[group][0]+rel,size,width,height)
                rows.append((*row, group, palette) if detailed else row)
        if valid and group == groups-1 and cursor == directory[group][1]:
            yield rows
            count += 1
            if count >= MAX_BANKS:
                return


def observations(ram, check, *, variants=False):
    """Capture full CI8 tiled loads and the immediately preceding 256-color TLUT."""
    result = {}
    for match in _LOAD.finditer(ram):
        check()
        at = match.start()
        if at % 8 or at < 48:
            continue
        source, load, sync, block, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
        width, height = ((bounds[1] >> 14) & 1023)+1, ((bounds[1] >> 2) & 1023)+1
        if ((source[0] >> 21 & 7,source[0] >> 19 & 3) != (2,1)
                or (tile[0] >> 21 & 7,tile[0] >> 19 & 3) != (2,1)
                or sync != (0xe6000000,0) or pipe != (0xe7000000,0)
                or block[0] != 0xf4000000 or bounds[0] != 0xf2000000
                or block[1] & 0x003003 or (block[1] & 0xffffff) != (bounds[1] & 0xffffff)
                or (source[0]&0xfff)+1 != width or not 1 <= width <= 512 or not 1 <= height <= 512
                or (tile[0] >> 9 & 511)*8 != (width+7)//8*8
                or load[1] >> 24 != block[1] >> 24 or tile[1] >> 24 != bounds[1] >> 24):
            continue
        # A TLUT load may be separated by other tiles. Restrict the search to
        # the same nearby display-list sequence and use the last valid load.
        palette = None
        for p in range(max(0,at-2048),at-47,8):
            words = list(_COMMAND.iter_unpack(ram[p:p+48]))
            if (words[0][0] == 0xfd100000 and words[1] == (0xe8000000,0)
                    and words[2] == (0xf5000100,0x07000000) and words[3] == (0xe6000000,0)
                    and words[4] == (0xf0000000,0x073fc000) and words[5] == (0xe7000000,0)):
                pointer = words[0][1] & 0x1fffffff
                if pointer+512 <= len(ram):
                    palette = bytes(ram[pointer:pointer+512])
        pointer = source[1] & 0x1fffffff
        size = width*height
        if palette is None or size < 128 or pointer+size > len(ram):
            continue
        pixels = bytes(ram[pointer:pointer+size])
        if len(set(pixels)) < 4 or len(set(palette)) < 4:
            continue
        key = (width,height,hashlib.sha256(pixels).digest())
        if variants:
            result.setdefault(key, set()).add(palette)
        else:
            result.setdefault(key, palette)
        if len(result) >= 512:
            break
    return result


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    seen = defaultdict(set)
    for ram in snapshots:
        for key, palettes in observations(ram, check, variants=True).items():
            seen[key].update(palettes)
    if not seen:
        return []
    dimensions = {(w, h) for w, h, _ in seen}
    result = []
    expanded = 0
    parsed = list(banks(image, check, detailed=True))
    matches = defaultdict(list)
    sources = defaultdict(set)
    # Count all sources of captured pixels before using a match to infer a
    # group palette: identical bytes in two records cannot identify either.
    for bank_no, bank in enumerate(parsed):
        for start, size, width, height, group, palette_id in bank:
            check()
            if (width, height) not in dimensions:
                continue
            expanded += width*height
            if expanded > MAX_EXPANDED:
                return result
            decoded = unpack(image[start:start+size], width*height)
            if decoded is None:
                continue
            key = (width, height, hashlib.sha256(decoded).digest())
            if key in seen:
                sources[key].add(start)
                matches[(bank_no, group, palette_id)].append((start, size, width, height, key))

    observed_offsets = set()
    for (bank_no, group, palette_id), rows in matches.items():
        for start, size, width, height, key in rows:
            # Preserve the existing captured preview even if this texture can
            # be found at another offset. Inference below is stricter.
            palette = sorted(seen[key])[0]
            result.append(dict(offset=start, size=size, kind='image', media='image', layout=LAYOUT,
                               confidence='validated', label=f'CI8 {width}×{height} · captured sprite',
                               width=width, height=height, format='ci8', palette=palette.hex(), palettes=1,
                               preview_settings=dict(source='rom', format='auto', display_format='CI8', offset=start),
                               reason='A bounded sprite table and end-marked stream decode to the complete pixels in a captured CI8 tile; its palette was captured with the load.'))
            observed_offsets.add(start)

    inferred = 0
    for (bank_no, group, palette_id), rows in matches.items():
        check()
        unique = [(start, key, next(iter(seen[key]))) for start, _, _, _, key in rows
                  if len(sources[key]) == 1 and len(seen[key]) == 1]
        # Refuse the entire group on conflicting captures, including an
        # ambiguous source; never select whichever palette happened to be last.
        if (len({key[2] for _, key, _ in unique}) < 2
                or any(len(seen[key]) != 1 or len(sources[key]) != 1 for _, _, _, _, key in rows)
                or len({palette for _, _, palette in unique}) != 1):
            continue
        palette = unique[0][2]
        evidence = sorted(start for start, _, _ in unique)
        for start, size, width, height, other_group, other_palette in parsed[bank_no]:
            if other_group != group or other_palette != palette_id or start in observed_offsets:
                continue
            check()
            expanded += width*height
            if expanded > MAX_EXPANDED:
                return result
            if unpack(image[start:start+size], width*height) is None:
                continue
            inferred += 1
            if inferred > MAX_INFERRED:
                return result
            result.append(dict(offset=start, size=size, kind='image', media='image', layout=LAYOUT,
                               confidence='inferred', label=f'CI8 {width}×{height} · group palette inferred',
                               width=width, height=height, format='ci8', palette=palette.hex(), palettes=1,
                               palette_evidence_offsets=evidence,
                               preview_settings=dict(source='rom', format='auto', display_format='CI8', offset=start),
                               reason='Several independently captured sprites in this group share the same stored identifier and captured palette. This sprite and its runtime use are inferred.'))
    return result


def preview(image, asset, selection):
    start,size,width,height = (asset[k] for k in ('offset','size','width','height'))
    if not 0 <= start <= len(image)-size or not (pixels := unpack(image[start:start+size],width*height)):
        raise formats.AssetError('The sprite stream changed. Scan ROM Explorer again.')
    try:
        palette = bytes.fromhex(asset['palette'])
    except (KeyError,ValueError,TypeError) as error:
        raise formats.AssetError('The captured sprite palette is missing. Scan ROM Explorer again.') from error
    if len(palette) != 512:
        raise formats.AssetError('The captured sprite palette changed. Scan ROM Explorer again.')
    result = formats.preview(pixels+palette,dict(format='ci8',offset=0,width=width,height=height,
                                                   palette_offset=len(pixels),palette_format='rgba5551-be'))
    result['settings'] = asset['preview_settings']
    result['details']['note'] = asset['reason']
    return result
