"""Textures proven by submitted graphics tasks and indexed LZW resources."""
import hashlib
import struct

from .. import formats
from . import indexed_lzw

LAYOUT = 'runtime-lzw-textures'
_MAX_PACKED = 2 * 1024 * 1024
_MAX_TOTAL = 64 * 1024 * 1024


def directories(image, check=lambda: None):
    """Find bounded directories of raw and size-prefixed compressed files."""
    seen = set()
    pos = image.find(b'\0\0\0\1', 8)
    while pos >= 0:
        if not pos & 0xffff:
            check()
        at = pos-8
        if at % 4 == 0:
            def record(offset):
                if offset < 0 or offset+12 > len(image):
                    return None
                start, end, kind = struct.unpack_from('>3I', image, offset)
                if kind not in (0, 1) or not 0 < start < end <= len(image) or (start | end) & 15:
                    return None
                return start, end, kind
            left = at
            while record(left-12) and at-left < 12*4096:
                left -= 12
            if left not in seen:
                seen.add(left)
                entries = []
                for offset in range(left, min(len(image)-11, left+12*4096), 12):
                    if not (item := record(offset)):
                        break
                    entries.append(item)
                if len(entries) >= 8 and sum(kind == 1 for _, _, kind in entries) >= 4:
                    yield entries
        pos = image.find(b'\0\0\0\1', pos+4)


def _commands(ram, task):
    if len(task) != 64:
        return
    words = struct.unpack('>16I', task)
    start, size = words[12] & 0x1fffffff, words[13]
    if words[0] != 1 or start & 7 or not 8 <= size <= 0x40000 or size & 7 or start+size > len(ram):
        return
    for at in range(start, start+size-64, 8):
        op = ram[at]
        if op == 0xb8 or op == 6 and ram[at+1] == 1:
            break
        w = [struct.unpack_from('>2I', ram, at+i*8) for i in range(8)]
        source, loadtile, sync, load, pipe, tile, bounds, palette = w
        if ((source[0] >> 21 & 7, source[0] >> 19 & 3) != (2, 1) or source[0] >> 24 != 0xfd
                or loadtile[0] >> 24 != 0xf5 or sync != (0xe6000000, 0)
                or load[0] >> 24 != 0xf4 or pipe != (0xe7000000, 0)
                or tile[0] >> 24 != 0xf5 or (tile[0] >> 21 & 7, tile[0] >> 19 & 3) != (2, 0)
                or bounds[0] >> 24 != 0xf2 or palette[0] != 0xfd100000
                or (loadtile[1] >> 24 & 7) != (load[1] >> 24 & 7)
                or (tile[1] >> 24 & 7) != (bounds[1] >> 24 & 7)):
            continue
        # Palette loading follows immediately; the submitted task fixes both
        # the source and the render tile at the time this palette was used.
        following = [struct.unpack_from('>2I', ram, at+i*8) for i in range(8, 13)
                     if at+(i+1)*8 <= start+size]
        if (len(following) != 5 or following[0] != (0xe8000000, 0)
                or following[1][0] >> 24 != 0xf5 or following[2] != (0xe6000000, 0)
                or following[3][0] >> 24 != 0xf0 or following[4] != (0xe7000000, 0)
                or (following[1][1] >> 24 & 7) != (following[3][1] >> 24 & 7)):
            continue
        if not any(ram[p] in (0xbf, 0xb1, 0xb5, 0xe4, 0xe5)
                   for p in range(at+13*8, min(start+size, at+40*8), 8)):
            continue
        count = ((following[3][1] >> 14) & 1023)+1
        pal = (tile[1] >> 20) & 15
        pointer = palette[1] & 0x1fffffff
        if count < 16*(pal+1) or pointer+32*(pal+1) > len(ram):
            continue
        colors = bytes(ram[pointer+32*pal:pointer+32*(pal+1)])
        if len(set(struct.iter_unpack('>H', colors))) < 4:
            continue
        pointer = source[1] & 0x1fffffff
        if pointer+128 > len(ram):
            continue
        yield pointer, colors


def regions(image, frames, *, check=lambda: None):
    """Only report a whole image whose transformed pixels match the submitted frame."""
    observations = [(ram, pointer, colors) for ram, task in frames
                    for pointer, colors in _commands(ram, task)]
    if not observations:
        return []
    streams, total, seen = [], 0, set()
    for entries in directories(image, check):
        for start, end, kind in entries:
            if kind != 1 or (start, end) in seen or end-start > _MAX_PACKED:
                continue
            seen.add((start, end))
            result = indexed_lzw.decode(image[start:end])
            if not result:
                continue
            raw, _ = result
            total += len(raw)
            if total > _MAX_TOTAL:
                break
            streams.append((start, end, raw))
    found = {}
    for ram, pointer, colors in observations:
        check()
        needle = bytes((v << 4 | v >> 4) & 255 for v in ram[pointer:pointer+128])
        if len(set(needle)) < 4:
            continue
        matches = {}
        for start, end, raw in streams:
            pos = raw.find(needle)
            while pos >= 0:
                # A display list can address a subrectangle of a larger image.
                # Locate a bounded preceding header, then require every byte of
                # that complete image to match the observed RAM image.
                for header in range(max(0, pos-0x20000) & ~3, max(0, pos-11), 4):
                    if header+12 > len(raw):
                        break
                    flags, width, height, _, _ = struct.unpack_from('>I4H', raw, header)
                    pixel = header+12
                    size = (width*height+1)//2
                    if (flags >> 24 != 0x80 or not 4 <= width <= 512 or not 4 <= height <= 512
                            or width & 1 or not pixel <= pos < pixel+size or pixel+size > len(raw)):
                        continue
                    address = pointer-(pos-pixel)
                    if address < 0 or address+size > len(ram):
                        continue
                    pixels = raw[pixel:pixel+size]
                    if any(((v << 4 | v >> 4) & 255) != ram[address+i] for i, v in enumerate(pixels)):
                        continue
                    key = start, pixel, colors
                    matches[key] = dict(offset=pixel, width=width, height=height, palette=colors.hex(),
                                      label=f'{width}×{height} CI4 · captured palette', frames=1, palettes=1,
                                      levels=[dict(width=width, height=height, offset=0)],
                                      preview_settings=dict(format='ci4', width=width, height=height, offset=pixel))
                pos = raw.find(needle, pos+1)
        if len(matches) == 1:
            found.update(matches)
    groups = {}
    for (start, _, _), item in found.items():
        groups.setdefault(start, []).append(item)
    return [dict(offset=start, size=next(end-start for a, end, _ in streams if a == start),
                 kind='image', media='image', layout=LAYOUT, confidence='validated',
                 label='Runtime-backed compressed textures', textures=items, texture_count=len(items),
                 frames=1, palettes=1, levels=items[0]['levels'],
                 digest=hashlib.sha256(next(raw for a, _, raw in streams if a == start)).hexdigest(),
                 preview_settings=dict(source='rom', format='auto', offset=start, width=items[0]['width'],
                                       height=items[0]['height'], display_format='ci4'),
                 reason='A submitted graphics task and a complete matching image establish the pixels; '
                        'colors are captured from that task and can reflect runtime changes.')
            for start, items in groups.items()]


def preview(image, asset, selection):
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    result = indexed_lzw.decode(image[asset['offset']:asset['offset']+asset['size']])
    if not result:
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.')
    raw, _ = result
    if hashlib.sha256(raw).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.')
    width, height, offset = item['width'], item['height'], item['offset']
    length = width*height//2
    try:
        palette = bytes.fromhex(item['palette'])
    except (TypeError, ValueError):
        raise formats.AssetError('The captured palette is invalid. Scan ROM Explorer again.') from None
    if len(palette) != 32 or offset < 0 or offset+length > len(raw):
        raise formats.AssetError('The texture bounds changed. Scan ROM Explorer again.')
    pixels = bytes((v << 4 | v >> 4) & 255 for v in raw[offset:offset+length])
    preview = formats.preview(pixels+palette, dict(format='ci4', width=width, height=height,
                                                    offset=0, palette_offset=len(pixels)))
    preview['details']['note'] = asset['reason']
    preview['settings'] = dict(source='rom', format='auto', offset=asset['offset'], texture=slot)
    return preview


def has_resources(image, check=lambda: None):
    """Only spend a frame observation on a directory with several valid streams."""
    for entries in directories(image, check):
        count = 0
        for start, end, kind in entries:
            if kind == 1 and end-start <= _MAX_PACKED and indexed_lzw.decode(image[start:end]):
                count += 1
                if count >= 4:
                    return True
    return False
