"""CI8 image rows evidenced by captured F3DEX tiled loads and a runtime TLUT."""
import hashlib
import struct

from .. import formats

LAYOUT = 'runtime-tiled-ci8'
CI4_LAYOUT = 'runtime-tiled-physical-ci4'


def ci4_regions(image, snapshots, *, check=lambda: None):
    """Find contiguous CI4 rows loaded as bytes with an independently matched TLUT."""
    from .runtime_full_tiled import _COMMAND, _LOAD

    found = {}
    for ram in snapshots:
        groups = {}
        for match in _LOAD.finditer(ram):
            check()
            if match.start() % 8 or match.end()+48 > len(ram):
                continue
            source, load, sync, block, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
            if (source[0] & 0xfffff000 != 0xfd480000 or load[0] & 0xfffc0000 != 0xf5480000
                    or tile[0] & 0xfffc0000 != 0xf5400000 or sync != (0xe6000000, 0)
                    or pipe != (0xe7000000, 0) or block[0] >> 24 != 0xf4 or bounds[0] >> 24 != 0xf2
                    or load[1] >> 24 != block[1] >> 24 or tile[1] >> 24 != bounds[1] >> 24):
                continue
            left, top = ((block[0] >> 12) & 0xfff)//4, (block[0] & 0xfff)//4
            right, bottom = ((block[1] >> 12) & 0xfff)//4, (block[1] & 0xfff)//4
            if (block[0] & 0x003003 or block[1] & 0x000003 or (block[1] >> 12) & 3 != 2 or bounds[0] & 0x003003
                    or bounds[1] & 0x003003 or left > right or top > bottom
                    or ((bounds[0] >> 12) & 0xfff)//4 != left*2
                    or ((bounds[1] >> 12) & 0xfff)//4 != right*2+1
                    or (bounds[0] & 0xfff)//4 != top or (bounds[1] & 0xfff)//4 != bottom):
                continue
            stride = (source[0] & 0xfff)+1
            width_bytes = right-left+1
            if (not 8 <= stride <= 512 or right >= stride or bottom >= 512
                    or (tile[0] >> 9 & 511)*8 != (width_bytes+7)//8*8
                    or (load[0] & 0x3ffff) != (tile[0] & 0x3ffff)):
                continue
            palette_source, tile_sync, palette_tile, palette_sync, palette_load, palette_pipe = (
                _COMMAND.unpack_from(ram, match.end()+8*i) for i in range(6))
            if (palette_source[0] != 0xfd100000 or tile_sync != (0xe8000000, 0)
                    or palette_tile != (0xf5000100, 0x07000000) or palette_sync != (0xe6000000, 0)
                    or palette_load != (0xf0000000, 0x073fc000) or palette_pipe != (0xe7000000, 0)):
                continue
            pointer = source[1] & 0x1fffffff if 0x80000000 <= source[1] < 0xc0000000 else source[1]
            palette = (palette_source[1] & 0x1fffffff if 0x80000000 <= palette_source[1] < 0xc0000000
                       else palette_source[1])
            index = (tile[1] >> 20) & 15
            if pointer >= len(ram) or palette+512 > len(ram):
                continue
            key = (pointer, palette, index, stride, left, right)
            groups.setdefault(key, set()).add((top, bottom))
        for (pointer, palette, index, stride, left, right), spans in groups.items():
            check()
            height = 0
            for start, end in sorted(spans):
                if start > height:
                    break
                height = max(height, end+1)
            size = stride*height
            if height < 2 or size < 128 or size > 65536 or pointer+size > len(ram):
                continue
            pixels = bytes(ram[pointer:pointer+size])
            colors = bytes(ram[palette:palette+512])
            if len(set(pixels)) < 8 or len(set(colors)) < 8:
                continue
            offset, palette_offset = image.find(pixels), image.find(colors)
            if (offset < 0 or image.find(pixels, offset+1) >= 0 or palette_offset < 0
                    or image.find(colors, palette_offset+1) >= 0):
                continue
            width = (right-left+1)*2
            key = (offset, palette_offset, index, stride, left, width, height)
            found[key] = dict(offset=offset, size=size, kind='image', media='image', layout=CI4_LAYOUT,
                confidence='validated', label=f'CI4 {width}×{height} · observed tiled rows', format='ci4',
                width=width, height=height, row_stride=stride, row_start=left,
                palette_offset=palette_offset, palette_index=index,
                pixels_sha256=hashlib.sha256(pixels).hexdigest(), palette_sha256=hashlib.sha256(colors).hexdigest(),
                preview_settings=dict(source='rom', format='auto', offset=offset),
                reason='Contiguous captured CI4 tile rows and their complete TLUT uniquely match the cartridge; '
                       'only the observed columns are shown.')
    return list(found.values())


def preview_ci4(image, asset, selection):
    offset, size = asset['offset'], asset['size']
    width, height = asset['width'], asset['height']
    stride, start = asset['row_stride'], asset['row_start']
    palette_offset, index = asset['palette_offset'], asset['palette_index']
    if (any(type(value) is not int for value in (offset, size, width, height, stride, start, palette_offset, index))
            or not 2 <= width <= 1024 or not 2 <= height <= 512 or not 8 <= stride <= 512
            or not 128 <= size <= 65536 or not 0 <= offset <= len(image)-size or size != stride*height or width % 2
            or not 0 <= start <= stride-width//2 or not 0 <= index < 16
            or not 0 <= palette_offset <= len(image)-512):
        raise formats.AssetError('The observed tiled texture changed. Scan ROM Explorer again.')
    if (hashlib.sha256(image[offset:offset+size]).hexdigest() != asset.get('pixels_sha256')
            or hashlib.sha256(image[palette_offset:palette_offset+512]).hexdigest() != asset.get('palette_sha256')):
        raise formats.AssetError('The observed tiled texture changed. Scan ROM Explorer again.')
    pixels = b''.join(image[offset+y*stride+start:offset+y*stride+start+width//2] for y in range(height))
    palette = image[palette_offset+index*32:palette_offset+(index+1)*32]
    result = formats.preview(bytes(pixels)+bytes(palette), dict(format='ci4', width=width, height=height,
                             offset=0, palette_offset=len(pixels), palette_format='rgba5551-be'))
    result['details']['note'] = asset['reason']
    result['settings'] = asset['preview_settings']
    return result


def regions(image, snapshots, *, check=lambda: None):
    """Match complete observed source rows and the TLUT's original prefix to the image."""
    found = {}
    for ram in snapshots:
        palette = None
        candidates = {}
        for at in range(0, len(ram)-80, 8):
            if not at % 0x40000:
                check()
            command, pointer = struct.unpack_from('>II', ram, at)
            if command >> 24 != 0xfd or not 0x80000000 <= pointer < 0x80800000:
                continue
            pointer &= 0x1fffffff
            # A 256-entry RGBA TLUT with the conventional F3DEX load sequence.
            next_commands = [struct.unpack_from('>II', ram, i) for i in range(at+8, at+64, 8)]
            if command & 0xffff0000 == 0xfd100000 and pointer+512 <= len(ram):
                if (any(a >> 24 == 0xf0 and ((b >> 14) & 1023)+1 == 256 for a,b in next_commands)
                        and any(a == 0xba000e02 and b == 0x8000 for a,b in next_commands)):
                    palette = (pointer, at)
                continue
            if command >> 19 & 31 != 9 or palette is None or at-palette[1] > 0x4000:
                continue
            width = (command & 0xfff)+1
            if not 8 <= width <= 512 or width % 8:
                continue
            tile = None
            for i,(a,b) in enumerate(next_commands):
                if a >> 24 == 0xfd:
                    break
                if a >> 24 == 0xf4:
                    left, top = ((a >> 12) & 0xfff)//4, (a & 0xfff)//4
                    right, bottom = ((b >> 12) & 0xfff)//4, (b & 0xfff)//4
                    if (left <= right < width and top <= bottom < 512
                            and any(x >> 24 == 0xf2 for x,_ in next_commands[i+1:])
                            and any(x >> 24 in (0xe4,0xe5) for x,_ in next_commands[i+1:])):
                        tile = (left, top, right, bottom)
                    break
            if tile:
                key = (pointer, palette[0], width)
                old = candidates.get(key)
                candidates[key] = max(tile[3]+1, old or 0)
        for (pointer, pal, width), height in candidates.items():
            check()
            size = width*height
            if size < 128 or pointer+size > len(ram):
                continue
            pixels = bytes(ram[pointer:pointer+size])
            if len(set(pixels)) < 8:
                continue
            offset = image.find(pixels)
            if offset < 0 or image.find(pixels, offset+1) >= 0:
                continue
            colors = bytes(ram[pal:pal+512])
            # Runtime can tint a palette. Its unique unchanged prefix ties it
            # to the image; the actual captured colours are retained for preview.
            anchor = colors[:96]
            if len(set(anchor)) < 8:
                continue
            palette_offset = image.find(anchor)
            if (palette_offset < 0 or image.find(anchor, palette_offset+1) >= 0
                    or not 96 <= offset-palette_offset <= 0x2000):
                continue
            key = (offset, width, height, hashlib.sha256(colors).digest())
            found[key] = dict(offset=offset, size=size, kind='image', media='image', layout=LAYOUT,
                              confidence='validated', label=f'CI8 {width}×{height} · observed rows',
                              width=width, height=height, format='ci8', palette=colors.hex(),
                              palette_offset=palette_offset, frames=1, palettes=1, palette_entries=[256],
                              levels=[dict(width=width, height=height, offset=0)],
                              preview_settings=dict(source='rom', format='auto', offset=offset,
                                                    width=width, height=height),
                              reason='Tiled loads bound these source rows, which uniquely match the image. The captured TLUT shares a unique palette prefix immediately before the pixels; runtime colours may be modified.')
    return list(found.values())


def preview(image, asset, selection):
    offset, size = asset['offset'], asset['size']
    if not 0 <= offset <= len(image)-size or size != asset['width']*asset['height']:
        raise formats.AssetError('The observed texture changed. Scan ROM Explorer again.')
    try:
        palette = bytes.fromhex(asset['palette'])
    except (KeyError, ValueError, TypeError):
        raise formats.AssetError('The observed palette is invalid. Scan ROM Explorer again.') from None
    start = asset['palette_offset']
    if len(palette) != 512 or not 0 <= start <= len(image)-96 or image[start:start+96] != palette[:96]:
        raise formats.AssetError('The observed palette changed. Scan ROM Explorer again.')
    data = bytes(image[offset:offset+size]) + palette
    result = formats.preview(data, dict(format='ci8', width=asset['width'], height=asset['height'],
                                        offset=0, palette_offset=size, palette_format='rgba5551-be'))
    result['details']['note'] = asset['reason']
    result['settings'] = asset['preview_settings']
    return result
