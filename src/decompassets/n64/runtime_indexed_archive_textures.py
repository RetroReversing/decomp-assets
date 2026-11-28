"""Match task-reached indexed texture loads to bounded archive members."""
import hashlib
import struct

from .. import formats
from . import indexed_runtime_archive, runtime_direct_models

LAYOUT = 'runtime-indexed-archive-texture'
_MAX_EXPANDED = 128 * 1024 * 1024


def observations(ram, check=lambda: None):
    """Follow captured Fast3D lists, retaining the active CI8 palette."""
    found = {}
    for root in runtime_direct_models._tasks(ram):
        segments = {}
        stack = []
        pc = root
        palette = None

        def resolve(pointer, segments=segments):
            slot = pointer >> 24
            if slot in (0x80, 0xa0):
                return pointer & 0x1fffffff
            return segments.get(slot, -0x1000000) + (pointer & 0xffffff)

        for step in range(65536):
            if step % 1024 == 0:
                check()
            if pc % 8 or not 0 <= pc <= len(ram)-8:
                break
            word, pointer = struct.unpack_from('>II', ram, pc)
            op = word >> 24
            if op == 0xbc and word & 255 == 6 and not (word >> 8 & 0xffff) % 4:
                slot = (word >> 8 & 0xffff) // 4
                if slot < 16 and pointer >> 24 in (0, 0x80, 0xa0):
                    segments[slot] = pointer & 0x1fffffff
            elif op == 6:
                dest = resolve(pointer)
                if dest % 8 or not 0 <= dest <= len(ram)-8 or len(stack) >= 32:
                    break
                if not word & 0x10000:
                    stack.append(pc+8)
                pc = dest
                continue
            elif op == 0xb8:
                if not stack:
                    break
                pc = stack.pop()
                continue
            elif op == 0xfd and pc+56 <= len(ram):
                commands = list(struct.iter_unpack('>II', ram[pc:pc+56]))
                address = resolve(pointer)
                if word == 0xfd100000:
                    palette = None
                if (word == 0xfd100000 and commands[1:6] == [(0xe8000000, 0),
                        (0xf5000100, 0x07000000), (0xe6000000, 0),
                        (0xf0000000, 0x073fc000), (0xe7000000, 0)]):
                    palette = bytes(ram[address:address+512]) if 0 <= address <= len(ram)-512 else None
                elif (word == 0xfd500000 and palette is not None
                        and commands[1][0] == 0xf5500000 and commands[2] == (0xe6000000, 0)
                        and commands[3][0] == 0xf3000000 and commands[4] == (0xe7000000, 0)
                        and commands[5][0] >> 19 == 0xf5480800 >> 19 and commands[6][0] == 0xf2000000):
                    width = (commands[6][1] >> 14 & 1023)+1
                    height = (commands[6][1] >> 2 & 1023)+1
                    size = width*height
                    if (size >= 128 and width <= 512 and height <= 512
                            and (commands[6][1] & 0x003003) == 0
                            and (commands[5][0] >> 9 & 511)*8 == (width+7)//8*8
                            and ((commands[3][1] >> 12 & 0xfff)+1)*2 == size
                            and 0 <= address <= len(ram)-size):
                        pixels = bytes(ram[address:address+size])
                        if len(set(pixels)) >= 4 and len(set(palette)) >= 4:
                            found[(width, height, hashlib.sha256(pixels).digest(), palette)] = pixels
                            if len(found) >= 512:
                                return found
            pc += 8
    return found


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    rows = indexed_runtime_archive.members(image, check)
    if not rows:
        return []
    observed = {}
    for ram in snapshots:
        observed.update(observations(ram, check))
    if not observed:
        return []
    streams = []
    expanded = 0
    for row in rows:
        check()
        try:
            data = indexed_runtime_archive.unpack(image, row)
        except formats.AssetError:
            continue
        expanded += len(data)
        if expanded > _MAX_EXPANDED:
            break
        streams.append((row, data))
    grouped = {}
    for (width, height, digest, palette), pixels in observed.items():
        check()
        matches = []
        for row, data in streams:
            offset = data.find(pixels)
            if offset >= 0:
                matches.append((row, data, offset))
                if data.find(pixels, offset+1) >= 0:
                    matches.append((row, data, offset+1))
        if len(matches) != 1:
            continue
        row, data, offset = matches[0]
        key = row['start']
        if key not in grouped:
            grouped[key] = dict(offset=key, size=row['end']-key, compressed=row['compressed'],
                digest=hashlib.sha256(data).hexdigest(), kind='image', media='image', layout=LAYOUT,
                confidence='validated', label='Runtime-backed compressed textures', textures=[],
                frames=1, palettes=1, preview_settings=dict(source='rom', format='auto', offset=key),
                reason='Task-reached pixels match a unique bounded archive member; the palette was captured from the graphics task.')
        grouped[key]['textures'].append(dict(offset=offset, width=width, height=height, palette=palette.hex(),
            label=f'{width}×{height} CI8 · captured palette', frames=1, palettes=1,
            levels=[dict(width=width, height=height, offset=0)],
            preview_settings=dict(format='ci8', width=width, height=height, offset=offset)))
    for asset in grouped.values():
        asset['texture_count'] = len(asset['textures'])
        first = asset['textures'][0]
        asset['levels'] = first['levels']
        asset['width'], asset['height'], asset['format'] = first['width'], first['height'], 'ci8'
        asset['preview_settings'].update(width=first['width'], height=first['height'], display_format='ci8')
    return list(grouped.values())


def preview(image, asset, selection):
    row = dict(start=asset['offset'], end=asset['offset']+asset['size'], compressed=asset['compressed'])
    data = indexed_runtime_archive.unpack(image, row)
    if hashlib.sha256(data).hexdigest() != asset['digest']:
        raise formats.AssetError('The compressed texture resource changed. Scan ROM Explorer again.')
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    start, size = item['offset'], item['width']*item['height']
    try:
        palette = bytes.fromhex(item['palette'])
    except (KeyError, ValueError, TypeError) as error:
        raise formats.AssetError('The captured palette is missing. Scan ROM Explorer again.') from error
    if len(palette) != 512 or not 0 <= start <= len(data)-size:
        raise formats.AssetError('The captured texture changed. Scan ROM Explorer again.')
    pixels = data[start:start+size]
    result = formats.preview(pixels+palette, dict(format='ci8', offset=0, width=item['width'],
        height=item['height'], palette_offset=len(pixels), palette_format='rgba5551-be'))
    result['settings'] = dict(asset['preview_settings'], texture=slot)
    result['details']['note'] = asset['reason']
    return result
