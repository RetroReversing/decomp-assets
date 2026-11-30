"""Captured tiled CI8 images uniquely backed by checksum-validated RNC resources."""

import hashlib
import struct
from collections import defaultdict

from .. import formats, rnc
from . import runtime_full_tiled, runtime_task_textures

LAYOUT = 'runtime-rnc-tiled-ci8'
_MAX_IMAGE = 1024 * 512
_MAX_EXPANDED = 256 * 1024 * 1024
_MAX_BLOCK = 4 * 1024 * 1024
_MAX_GROUPS = 256
_MAX_TILES = 8192
_MAX_CAPTURES = 64
_MAX_CAPTURE_BYTES = 16 * 1024 * 1024
_MAX_MATCHES = 16


def _observed(ram, commands, check):
    """Full tiled images with a directly loaded, contiguous 256-color palette."""
    groups = {}
    tiles = 0
    command = runtime_full_tiled._COMMAND
    lookup = None
    lookup_at = {}
    for at in range(0, len(commands)-7, 8):
        word, value = command.unpack_from(commands, at)
        if word >> 24 == 0xba:
            shift, length = (word >> 8) & 0xff, word & 0xff
            if shift <= 14 and shift + length >= 16:
                lookup = (value >> 14) & 3
        if word >> 24 == 0xfd:
            lookup_at[at] = lookup
    for match in runtime_full_tiled._LOAD.finditer(commands):
        check()
        source, load, sync, block, pipe, tile, bounds = command.iter_unpack(match[0])
        width = (source[0] & 0xfff) + 1
        if (lookup_at.get(match.start()) != 2 or source[0] & 0xfffff000 != 0xfd080000
                or not 8 <= width <= 1024
                or source[1] >> 24 != 0x80 or load[0] & 0xfff80000 != 0xf5080000
                or tile[0] & 0xfff80000 != 0xf5080000 or sync != (0xe6000000, 0)
                or pipe != (0xe7000000, 0) or block[0] >> 24 != 0xf4 or bounds[0] >> 24 != 0xf2
                or (block[0] & 0xffffff) != (bounds[0] & 0xffffff)
                or (block[1] & 0xffffff) != (bounds[1] & 0xffffff)
                or load[1] >> 24 != block[1] >> 24 or tile[1] >> 24 != bounds[1] >> 24):
            continue
        left, top = ((block[0] >> 12) & 0xfff)//4, (block[0] & 0xfff)//4
        right, bottom = ((block[1] >> 12) & 0xfff)//4, (block[1] & 0xfff)//4
        if not (left <= right <= width and top <= bottom < 512):
            continue
        end = match.end()
        palette = None
        draw = command.unpack_from(commands, end)[0] >> 24 if end+8 <= len(commands) else None
        # The palette load follows a tile load and immediately precedes a draw.
        if end + 56 <= len(commands):
            extra = list(command.iter_unpack(commands[end:end+56]))
            if (extra[0][0] == 0xfd100000 and extra[0][1] >> 24 == 0x80
                    and extra[1] == (0xe8000000, 0) and extra[2] == (0xf5000100, 0x07000000)
                    and extra[3] == (0xe6000000, 0) and extra[4] == (0xf0000000, 0x073fc000)
                    and extra[5] == (0xe7000000, 0) and extra[6][0] >> 24 in (0xbf, 0xb1, 0xb5)):
                palette = extra[0][1] & 0xffffff
                draw = extra[6][0] >> 24
        if draw not in (0xbf, 0xb1, 0xb5):
            continue
        pointer = source[1] & 0xffffff
        key = (pointer, width)
        if key not in groups and len(groups) >= _MAX_GROUPS:
            continue
        item = groups.setdefault(key, {'rectangles': set(), 'palettes': set()})
        item['rectangles'].add((left, top, min(right, width-1), bottom))
        tiles += 1
        if tiles > _MAX_TILES:
            return []
        if palette is not None:
            item['palettes'].add(palette)
    results = []
    for (pointer, width), item in groups.items():
        rectangles = item['rectangles']
        height = max((bottom for _, _, _, bottom in rectangles), default=-1) + 1
        size = width * height
        if (not 2 <= height <= 512 or not 128 <= size <= _MAX_IMAGE
                or item['palettes'] != {pointer+size} or pointer+size+512 > len(ram)):
            continue
        rows = defaultdict(list)
        for left, top, right, bottom in rectangles:
            for row in range(top, bottom+1):
                rows[row].append((left, right))
        if len(rows) != height:
            continue
        for row in range(height):
            covered = -1
            for left, right in sorted(rows[row]):
                if left > covered+1:
                    break
                covered = max(covered, right)
            if covered < width-1:
                break
        else:
            pixels = bytes(ram[pointer:pointer+size])
            palette = bytes(ram[pointer+size:pointer+size+512])
            if len(set(pixels)) >= 4 and len(set(palette)) >= 4:
                results.append((pixels, palette, width, height))
    return results


def observations(snapshots, *, check=lambda: None):
    """Read complete F3DEX1 tasks; never trust an incomplete nested list."""
    found = set()
    tasks = 0
    captured_bytes = 0
    for ram in snapshots:
        at = 0
        while (at := ram.find(b'\0\0\0\1', at)) >= 0:
            check()
            task = at
            at += 4
            info = runtime_task_textures._task_info(ram, task)
            if info is None or info[1] != 1:
                continue
            tasks += 1
            if tasks > _MAX_CAPTURES:
                return []
            commands = runtime_task_textures._trace_f3dex1(ram, info[0], check)
            if commands:
                for observation in _observed(ram, commands, check):
                    if observation not in found:
                        captured_bytes += len(observation[0]) + len(observation[1])
                        if len(found) >= _MAX_CAPTURES or captured_bytes > _MAX_CAPTURE_BYTES:
                            return []
                        found.add(observation)
    return sorted(found, key=lambda row: (row[2], row[3], hashlib.sha256(row[0]).digest()))


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    """Find complete image and palette bytes, retaining bounded ambiguous sources."""
    captured = observations(snapshots, check=check)
    if not captured:
        return []
    matches = [[] for _ in captured]
    offset = expanded = 0
    minimum = min(len(pixels) + len(palette) for pixels, palette, _, _ in captured)
    while (offset := image.find(b'RNC\x01', offset)) >= 0:
        check()
        start = offset
        offset += 4
        if start+18 > len(image):
            continue
        size, packed = struct.unpack_from('>II', image, start+4)
        if not minimum <= size <= _MAX_BLOCK or not 0 < packed <= _MAX_BLOCK or start+18+packed > len(image):
            continue
        expanded += size
        if expanded > _MAX_EXPANDED:
            return []  # uniqueness is unproven if later resources were not checked
        progress(dict(phase='Checking captured RNC textures', done=start, total=len(image)))
        try:
            data, used = rnc.unpack_at(image, start, max_output=_MAX_BLOCK, max_packed=_MAX_BLOCK)
        except rnc.RncError:
            continue
        for index, (pixels, palette, width, height) in enumerate(captured):
            target = pixels + palette
            at = -1
            while len(matches[index]) <= _MAX_MATCHES:
                at = data.find(target, at+1)
                if at < 0:
                    break
                matches[index].append((start, used, at, width, height))
    grouped = defaultdict(list)
    for match in matches:
        if not 1 <= len(match) <= _MAX_MATCHES:
            continue
        candidates = [dict(offset=start, decoded_offset=at) for start, _, at, _, _ in match]
        reason = ('Complete runtime tiled pixels and palette match multiple checksum-validated RNC locations; '
                  'which location supplied the runtime image is unknown.' if len(match) > 1 else
                  'A complete runtime tiled load and adjacent 256-color palette match one checksum-validated RNC resource.')
        seen = set()
        for start, used, at, width, height in match:
            if (start, used) in seen:
                continue  # identical pixels in one resource need only one preview
            seen.add((start, used))
            grouped[(start, used)].append(dict(offset=at, width=width, height=height,
                                               palette_offset=at+width*height, frames=1, palettes=1,
                                               palette_entries=[256], source_candidates=candidates, reason=reason,
                                               levels=[dict(width=width, height=height, offset=0)],
                                               preview_settings=dict(format='ci8', width=width, height=height,
                                                                     offset=at)))
    result = []
    for (start, used), textures in sorted(grouped.items()):
        first = textures[0]
        result.append(dict(offset=start, size=used, kind='image', media='image', layout=LAYOUT,
                           confidence='validated', label='Captured tiled CI8 images · RNC resource',
                           digest=hashlib.sha256(image[start:start+used]).hexdigest(), textures=textures,
                           texture_count=len(textures), format='ci8', width=first['width'], height=first['height'],
                           frames=1, palettes=1, preview_settings=dict(source='rom', format='auto', offset=start),
                           reason=('At least one captured texture matches multiple RNC locations; its runtime source is unknown.'
                                   if any(len(texture['source_candidates']) > 1 for texture in textures) else
                                   'A complete runtime tiled load and adjacent 256-color palette match one checksum-validated RNC resource.')))
    return result


def preview(image, asset, selection):
    start, size = asset.get('offset'), asset.get('size')
    if (type(start) is not int or type(size) is not int or not 0 < size <= _MAX_BLOCK+18
            or not 0 <= start < start+size <= len(image)
            or hashlib.sha256(image[start:start+size]).hexdigest() != asset.get('digest')):
        raise formats.AssetError('The compressed texture changed. Scan ROM Explorer again.')
    try:
        data, used = rnc.unpack_at(image, start, max_output=_MAX_BLOCK, max_packed=_MAX_BLOCK)
        if used != size:
            raise ValueError
        textures = asset['textures']
        index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(textures)-1)
        item = textures[index]
        width, height, offset, palette = (item[k] for k in ('width', 'height', 'offset', 'palette_offset'))
        if (any(type(x) is not int for x in (width, height, offset, palette))
                or not 8 <= width <= 1024 or not 2 <= height <= 512 or width*height > _MAX_IMAGE
                or not 0 <= offset <= len(data)-width*height or palette != offset+width*height
                or palette+512 > len(data)):
            raise ValueError
    except (KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The compressed texture settings changed. Scan ROM Explorer again.') from None
    result = formats.preview(data, dict(format='ci8', width=width, height=height, offset=offset,
                                        palette_offset=palette, palette_format='rgba5551-be'))
    result['details']['note'] = item.get('reason', asset['reason'])
    result['settings'] = dict(source='rom', format='auto', offset=start, texture=index)
    return result
