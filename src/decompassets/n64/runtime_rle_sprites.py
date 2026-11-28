"""Bounded indexed sprite streams backed by loader and runtime evidence."""
from .. import formats
from .paired_resource_textures import _COMMAND, _FORMATS, _LOAD

LAYOUT = 'runtime-rle-sprite-bank'
_MAX_OUTPUT = 4 * 1024 * 1024


def decode_window(data):
    """Decode a terminated byte stream with bounded sliding-window commands."""
    out = bytearray()
    pos, window = 0, 4
    multipliers = (1, 1, 1, 1, 1, 2, 2, 2)
    offsets = (-2, -1, 0, 1, 2, -1, 0, 1)
    while pos < len(data):
        cmd = data[pos]
        pos += 1
        if cmd == 0xff:
            return bytes(out), pos
        if cmd == 0x80:
            if pos+2 > len(data):
                return None
            window = int.from_bytes(data[pos:pos+2], 'big')
            pos += 2
            continue
        if cmd < 0x80 or 0x81 <= cmd < 0xa0:
            if cmd < 0x80:
                index = cmd >> 4
                distance = window*multipliers[index] + offsets[index]
                count = (cmd & 15)+1
            else:
                if pos >= len(data):
                    return None
                distance = data[pos]
                pos += 1
                count = (cmd & 31)+1
            if not 0 < distance <= len(out) or len(out)+count > _MAX_OUTPUT:
                return None
            for _ in range(count):
                out.append(out[-distance])
            continue
        if cmd < 0xc0:
            count = (cmd & 31)+1
            if pos+count > len(data) or len(out)+count > _MAX_OUTPUT:
                return None
            out.extend(data[pos:pos+count])
            pos += count
        elif cmd < 0xd0:
            if pos >= len(data):
                return None
            count = (cmd & 15)+2
            out.extend(bytes([data[pos]])*count)
            pos += 1
        elif cmd < 0xe0:
            out.extend(bytes((cmd & 15)+1))
        else:
            if not out:
                return None
            count = ((cmd & 15)+1)*(16 if cmd < 0xf0 else 1)
            out.extend(bytes([out[-1]])*count)
        if len(out) > _MAX_OUTPUT:
            return None
    return None


def decode_sprite(data, size):
    """Decode a bounded literal/zero/repeat stream to exactly `size` bytes."""
    out = bytearray()
    pos = 0
    while pos < len(data) and len(out) < size:
        cmd = data[pos]
        pos += 1
        if not cmd:
            return None
        if cmd < 0x80:
            if pos+cmd > len(data) or len(out)+cmd > size:
                return None
            out.extend(data[pos:pos+cmd])
            pos += cmd
        elif cmd < 0xc0:
            count = cmd & 63
            if len(out)+count > size:
                return None
            out.extend(bytes(count))
        elif cmd < 0xe0:
            count = (cmd & 31)*64
            if len(out)+count > size:
                return None
            out.extend(bytes(count))
        else:
            count = cmd & 31
            if pos >= len(data) or len(out)+count > size:
                return None
            out.extend(bytes([data[pos]])*count)
            pos += 1
    if len(out) != size or any(data[pos:]):
        return None
    return bytes(out)


def tables(image, check=lambda: None):
    """Find self-indexed segmented offset arrays ending at their own address."""
    seen = set()
    for segment in range(1, 16):
        marker = bytes([segment, 0, 0, 0])
        at = image.find(marker)
        while at >= 0:
            check()
            if at % 4 == 0:
                values = []
                for pos in range(at, min(len(image)-3, at+4096*4), 4):
                    value = int.from_bytes(image[pos:pos+4], 'big')
                    if value >> 24 != segment or values and value <= values[-1]:
                        break
                    values.append(value)
                if len(values) >= 9:
                    base = at-(values[-1] & 0xffffff)
                    if base >= 0 and base % 16 == 0 and base < at and all(
                            0 < b-a <= 0x10000 for a, b in zip(values, values[1:])):
                        key = base, at
                        if key not in seen:
                            seen.add(key)
                            yield base, at, [value & 0xffffff for value in values]
            at = image.find(marker, at+4)


def _arg(event, index):
    args = event.get('args', ())
    value = args[index] if index < len(args) else None
    return value.get('value') if value and value.get('kind') == 'constant' else None


def evidence(image, context, check=lambda: None):
    """Find loader-bounded streams and palette addresses stored by one function."""
    read = context.get('read_code')
    if not read:
        return []
    loaders, stored = [], []
    for fn in context.get('functions', ()):
        check()
        at, size, vram = fn.get('rom_offset'), fn.get('size', 0), fn.get('vram')
        if at is None or vram is None or not 0 < size <= 0x10000 or at+size > len(image):
            continue
        events = read(vram, image[at:at+size], gp=context.get('gp', 0), check=check)['events']
        calls = [event for event in events if event.get('kind') == 'call']
        for first, second in zip(calls, calls[1:]):
            source, staging, length = (_arg(first, i) for i in range(3))
            if (source is None or staging is None or length is None or _arg(second, 0) != staging
                    or (dest := _arg(second, 1)) is None or first.get('block') != second.get('block')
                    or not 0 < source < source+length <= len(image) or length > _MAX_OUTPUT
                    or not 0x80000000 <= dest < 0x80800000):
                continue
            loaders.append((source, length, dest & 0x1fffffff))
        values = {value['value'] for event in events if event.get('kind') == 'store'
                  if isinstance((value := event.get('value')), dict) and value.get('kind') == 'constant'}
        stored.append(values)
    result = []
    for source, length, dest in loaders:
        decoded = decode_window(image[source:source+length])
        if not decoded or any(image[source+decoded[1]:source+length]):
            continue
        raw, _ = decoded
        for values in stored:
            for pointer in values:
                group = (pointer, pointer+512, pointer+1024)
                if (all(value in values for value in group) and 0x80000000 <= pointer
                        and 0 <= (offset := (pointer & 0x1fffffff)-dest) <= len(raw)-1536):
                    palettes = [raw[offset+i*512:offset+(i+1)*512] for i in range(3)]
                    if all(len({palette[i:i+2] for i in range(0, 512, 2)}) >= 32 for palette in palettes):
                        result.append((source, length, dest, offset, raw))
    return result


def _tiles(ram):
    tiles = set()
    for match in _LOAD.finditer(ram):
        if match.start() % 8:
            continue
        source, load, sync, block, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
        kind, size = tile[0] >> 21 & 7, tile[0] >> 19 & 3
        width, height = ((bounds[1] >> 14) & 1023)+1, ((bounds[1] >> 2) & 1023)+1
        stride = (width*(4 << size)+7)//8
        count = stride*height
        load_bits = 4 << (load[0] >> 19 & 3)
        pointer = source[1]
        if (pointer >> 24 not in (0x80, 0xa0) or _FORMATS.get((kind, size)) != 'ci8'
                or sync != (0xe6000000, 0) or pipe != (0xe7000000, 0)
                or bounds[0] != 0xf2000000 or bounds[1] & 0x003003
                or tile[1] >> 24 != bounds[1] >> 24 or load[1] >> 24 != block[1] >> 24
                or (source[0] & 0x00f80000) != (load[0] & 0x00f80000)
                or (tile[0] >> 9 & 511)*8 != stride or width != 64 or height != 32
                or ((block[1] >> 12 & 0xfff)+1)*load_bits < count*8):
            continue
        pointer &= 0x1fffffff
        if pointer+count <= len(ram):
            tiles.add(pointer)
    return tiles


def regions(image, snapshots, context, *, check=lambda: None):
    """Require a whole decoded frame and both tile loads in captured memory."""
    import hashlib

    candidates = list(tables(image, check))
    if not candidates:
        return []
    common = evidence(image, context, check)
    if len(common) != 1:
        return []
    source, length, destination, palette_offset, raw = common[0]
    snapshots = list(snapshots)
    tile_sets = [_tiles(ram) for ram in snapshots]
    result = []
    for base, table, offsets in candidates:
        frames = []
        observed = []
        for index, (lo, hi) in enumerate(zip(offsets, offsets[1:])):
            if not index % 32:
                check()
            decoded = decode_sprite(image[base+lo:base+hi], 4096)
            if decoded is None:
                break
            frames.append((lo, hi))
            if len(set(decoded)) < 8:
                continue
            for ram, tiles in zip(snapshots, tile_sets):
                if destination+palette_offset+1536 > len(ram):
                    continue
                if ram[destination+palette_offset:destination+palette_offset+1536] != raw[palette_offset:palette_offset+1536]:
                    continue
                pos = ram.find(decoded)
                if (pos >= 0 and ram.find(decoded, pos+1) < 0 and pos in tiles and pos+2048 in tiles):
                    observed.append(index)
                    break
        else:
            if not observed:
                continue
            end = table+4*len(offsets)
            result.append(dict(offset=base, size=end-base, kind='image', layout=LAYOUT,
                               confidence='inferred', label='Runtime-backed indexed sprite bank',
                               width=64, height=64, frames=len(frames), palettes=3,
                               levels=[dict(width=64, height=64, offset=0)], palette_entries=[256]*3,
                               frame_offsets=[lo for lo, _ in frames], palette_offsets=[palette_offset+i*512 for i in range(3)],
                               offsets=offsets, common_offset=source, common_size=length, palette_base=palette_offset,
                               common_digest=hashlib.sha256(image[source:source+length]).hexdigest(),
                               bank_digest=hashlib.sha256(image[base:end]).hexdigest(), observed_frames=observed,
                               preview_settings=dict(source='rom', format='auto', offset=base, width=64, height=64),
                               reason='A self-indexed compressed bank decodes to frames seen in RAM with matching tile commands. '
                                      'Code stores three palette candidates from a loader-verified resource; individual palette selection is inferred.'))
    return result


def preview(image, asset, selection):
    import hashlib

    start, size = asset['offset'], asset['size']
    source, length = asset['common_offset'], asset['common_size']
    if (not 0 <= start <= len(image)-size or not 0 <= source <= len(image)-length
            or hashlib.sha256(image[start:start+size]).hexdigest() != asset['bank_digest']
            or hashlib.sha256(image[source:source+length]).hexdigest() != asset['common_digest']):
        raise formats.AssetError('The sprite resources changed. Scan ROM Explorer again.')
    frame = formats.integer(selection.get('frame', 0), 'Frame', 0, asset['frames']-1)
    palette = formats.integer(selection.get('palette', 0), 'Palette', 0, asset['palettes']-1)
    offsets = asset['offsets']
    pixels = decode_sprite(image[start+offsets[frame]:start+offsets[frame+1]], 4096)
    common = decode_window(image[source:source+length])
    if pixels is None or common is None:
        raise formats.AssetError('The sprite resources changed. Scan ROM Explorer again.')
    at = asset['palette_base']+palette*512
    if not 0 <= at <= len(common[0])-512:
        raise formats.AssetError('The sprite palette changed. Scan ROM Explorer again.')
    result = formats.preview(pixels+common[0][at:at+512], dict(format='ci8', offset=0, width=64, height=64,
                                                              palette_offset=4096, palette_format='rgba5551-be'))
    result['settings'] = dict(**asset['preview_settings'], frame=frame, palette=palette, mip=0)
    result['details']['note'] = asset['reason']
    return result
