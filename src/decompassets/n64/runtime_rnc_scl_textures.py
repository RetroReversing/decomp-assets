"""Task-reached indexed textures inside bounded chunked RNC resources."""
import hashlib
import re
import struct

from .. import formats, rnc
from . import runtime_direct_models

LAYOUT = 'runtime-rnc-scl-textures'
_MAX_EXPANDED = 128 * 1024 * 1024


def files(raw):
    """Require the complete contiguous file directory and its declared data size."""
    if len(raw) < 32 or raw[:4] != b'SCL\0':
        return []
    count, size, reserved, table, reserved2, data_start, reserved3 = struct.unpack_from('>7I', raw, 4)
    if (not 1 <= count <= 4096 or reserved or reserved2 or reserved3 or table != 32
            or data_start < table+count*8 or data_start > len(raw) or size != len(raw)-data_start):
        return []
    result = []
    cursor = 0
    for i in range(count):
        offset, length = struct.unpack_from('>2I', raw, table+8*i)
        if offset != cursor or not length or offset+length > size:
            return []
        result.append((data_start+offset, data_start+offset+length))
        cursor += length
    return result if cursor == size else []


def observations(ram, check=lambda: None):
    """Follow F3DEX2 tasks and pair CI4 loads with the palette active at drawing."""
    found = {}
    for root in list(runtime_direct_models._tasks(ram))[:32]:
        segments, stack, pc = {}, [], root
        palette = pending = None

        def resolve(pointer, segments=segments):
            slot = pointer >> 24
            if slot in (0x80, 0xa0):
                return pointer & 0x1fffffff
            return segments.get(slot, -0x1000000) + (pointer & 0xffffff)

        for step in range(65536):
            if not step % 1024:
                check()
            if pc % 8 or not 0 <= pc <= len(ram)-8:
                break
            word, pointer = struct.unpack_from('>2I', ram, pc)
            op = word >> 24
            if word >> 16 == 0xdb06 and not (word & 0xffff) % 4:
                slot = (word & 0xffff)//4
                if slot < 16 and pointer >> 24 in (0, 0x80, 0xa0):
                    segments[slot] = pointer & 0x1fffffff
            elif op == 0xde:
                dest = resolve(pointer)
                if dest % 8 or not 0 <= dest <= len(ram)-8 or len(stack) >= 32:
                    break
                if not word & 0x10000:
                    stack.append(pc+8)
                pc = dest
                continue
            elif op == 0xdf:
                if not stack:
                    break
                pc = stack.pop()
                continue
            elif op == 0xfd and pc+56 <= len(ram):
                commands = list(struct.iter_unpack('>II', ram[pc:pc+56]))
                address = resolve(pointer)
                if word == 0xfd100000:
                    palette = None
                    if (commands[1:6] == [(0xe8000000, 0), (0xf5000100, 0x07000000),
                            (0xe6000000, 0), (0xf0000000, 0x0703c000), (0xe7000000, 0)]
                            and 0 <= address <= len(ram)-32):
                        palette = bytes(ram[address:address+32])
                else:
                    pending = None
                    if (word == 0xfd500000 and commands[1][0] == 0xf5500000
                            and commands[2] == (0xe6000000, 0) and commands[3][0] == 0xf3000000
                            and commands[4] == (0xe7000000, 0) and commands[5][0] >> 19 == 0xf5400000 >> 19
                            and commands[6][0] == 0xf2000000):
                        width = (commands[6][1] >> 14 & 1023)+1
                        height = (commands[6][1] >> 2 & 1023)+1
                        size = width*height//2
                        if (width % 2 == 0 and width <= 512 and height <= 512 and 128 <= size <= 131072
                                and not commands[6][1] & 0x003003
                                and (commands[5][0] >> 9 & 511)*8 == (width//2+7)//8*8
                                and ((commands[3][1] >> 12 & 0xfff)+1)*2 == size
                                and 0 <= address <= len(ram)-size):
                            pending = (width, height, bytes(ram[address:address+size]))
            elif op in (0x05, 0x06, 0x07, 0xe4, 0xe5) and pending is not None:
                width, height, pixels = pending
                if palette is not None and len(set(palette)) >= 4 and len(set(pixels)) >= 4:
                    found[(width, height, hashlib.sha256(pixels).digest(), palette)] = pixels
                    if len(found) >= 512:
                        return found
                pending = None
            pc += 8
    return found


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    observed = {}
    for ram in snapshots:
        observed.update(observations(ram, check))
    if not observed:
        return []
    grouped = {}
    expanded = 0
    for match in re.finditer(rb'RNC\x81', image):
        check()
        layout = rnc.chunked(image, match.start())
        if not layout:
            continue
        try:
            if layout['size'] < 32:
                continue
            header = rnc.unpack_chunked(image, layout, 0, 4, check=check)
            if header != b'SCL\0' and layout['size'] > 4 * 1024 * 1024:
                continue
            expanded += layout['size']
            if expanded > _MAX_EXPANDED:
                break
            raw = rnc.unpack_chunked(image, layout, check=check)
        except rnc.RncError:
            continue
        directory = files(raw) if raw[:4] == b'SCL\0' else None
        if directory == []:
            continue
        for (width, height, digest, palette), pixels in observed.items():
            check()
            pixel = raw.find(pixels)
            if pixel < 0 or raw.find(pixels, pixel+1) >= 0:
                continue
            if directory is None:
                # Unnamed resources must contain the entire observed palette
                # immediately before the pixels, with one unambiguous match.
                pal = pixel-32
                if pal < 0 or raw[pal:pixel] != palette or raw.find(palette) != pal or raw.find(palette, pal+1) >= 0:
                    continue
            else:
                owner = next(((lo, hi) for lo, hi in directory if lo <= pixel and pixel+len(pixels) <= hi), None)
                if not owner:
                    continue
                lo, hi = owner
                pal = raw.find(palette, lo, hi)
                if pal < 0 or raw.find(palette, pal+1, hi) >= 0:
                    continue
            chunk = pixel//rnc.CHUNK_BYTES
            at, packed = layout['chunks'][chunk]
            key = at
            if key not in grouped:
                grouped[key] = dict(offset=at, size=packed+(packed & 1), stream=match.start(),
                    kind='image', media='image', layout=LAYOUT, confidence='validated',
                    label='Runtime-backed RNC textures', textures=[], frames=1, palettes=1,
                    preview_settings=dict(source='rom', format='auto', offset=at),
                    reason=('Task-reached pixels and their preceding palette match one bounded chunked RNC resource.'
                            if directory is None else
                            'Task-reached pixels and palette match a unique file in a bounded chunked RNC directory.'))
            grouped[key]['textures'].append(dict(width=width, height=height, pixel=pixel, palette_offset=pal,
                digest=hashlib.sha256(pixels+palette).hexdigest(), frames=1, palettes=1,
                levels=[dict(width=width, height=height, offset=0)],
                preview_settings=dict(format='ci4', width=width, height=height, offset=pixel, palette_offset=pal)))
    for asset in grouped.values():
        first = asset['textures'][0]
        asset.update(texture_count=len(asset['textures']), width=first['width'], height=first['height'],
                     format='ci4', levels=first['levels'])
        asset['preview_settings'].update(width=first['width'], height=first['height'], display_format='ci4')
    return list(grouped.values())


def preview(image, asset, selection):
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    layout = rnc.chunked(image, asset['stream'])
    if not layout:
        raise formats.AssetError('The compressed resource changed. Scan ROM Explorer again.')
    size = item['width']*item['height']//2
    try:
        pixels = rnc.unpack_chunked(image, layout, item['pixel'], item['pixel']+size)
        palette = rnc.unpack_chunked(image, layout, item['palette_offset'], item['palette_offset']+32)
    except rnc.RncError as error:
        raise formats.AssetError('The compressed texture changed. Scan ROM Explorer again.') from error
    if hashlib.sha256(pixels+palette).hexdigest() != item['digest']:
        raise formats.AssetError('The captured texture changed. Scan ROM Explorer again.')
    result = formats.preview(pixels+palette, dict(format='ci4', offset=0, width=item['width'],
        height=item['height'], palette_offset=len(pixels), palette_format='rgba5551-be'))
    result['settings'] = dict(asset['preview_settings'], texture=slot)
    result['details']['note'] = asset['reason']
    return result
