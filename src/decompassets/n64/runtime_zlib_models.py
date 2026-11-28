"""Runtime-called meshes whose vertices come from checksum-validated zlib streams."""
import hashlib
import re
import struct
import zlib

from .. import formats
from . import display_lists, display_meshes, mwo_graphics, runtime_deflate_models

LAYOUT = 'runtime-zlib-model'
_MAX_BYTES = 4 * 1024 * 1024
_MAX_TOTAL = 128 * 1024 * 1024


def _streams(image, check):
    total = 0
    for index, match in enumerate(re.finditer(rb'\x78[\x01\x5e\x9c\xda]', image)):
        if index % 128 == 0:
            check()
        at = match.start()
        if at % 4:
            continue
        decoder = zlib.decompressobj()
        try:
            data = decoder.decompress(image[at:at+_MAX_BYTES], _MAX_BYTES+1)
        except zlib.error:
            continue
        if not decoder.eof or not data or len(data) > _MAX_BYTES:
            continue
        total += len(data)
        if total > _MAX_TOTAL:
            break
        yield at, len(image[at:at+_MAX_BYTES])-len(decoder.unused_data), data


def _observed(ram, check):
    result = []
    for start in sorted(runtime_deflate_models._calls(ram, check)):
        parsed = display_meshes.geometry(ram, start, min(len(ram), start+0x8000), {128: 0})
        if not parsed:
            continue
        end, points, faces = parsed
        if len(faces) < 3 or any(len({p[axis] for p in points}) < 2 for axis in range(3)):
            continue
        commands = bytes(ram[start:end])
        loads = []
        for word, pointer in struct.iter_unpack('>II', commands):
            count = display_lists._vertex_count(word)
            if not count:
                continue
            if pointer >> 24 != 0x80 or (address := pointer & 0x1fffffff)+count*16 > len(ram):
                break
            loads.append((address, count))
        else:
            if loads and len(loads) <= 256:
                result.append((ram, commands, loads, len(points), len(faces)))
    return result[:128]


def _match(data, ram, loads):
    address, _ = loads[0]
    # Alpha is often set by the game after decompression. All positions,
    # texture coordinates and RGB/normal bytes must match for every load.
    needle = bytes(ram[address:address+15])
    if len(set(needle)) < 6:
        return []
    found = []
    at = data.find(needle)
    attempts = 0
    while at >= 0 and attempts < 4096:
        attempts += 1
        if at % 8 == 0:
            base = address-at
            if all(0 <= addr-base <= len(data)-n*16 and all(
                    data[addr-base+i:addr-base+i+15] == ram[addr+i:addr+i+15]
                    for i in range(0, n*16, 16)) for addr, n in loads):
                found.append(base)
        at = data.find(needle, at+1)
    return found if at < 0 else []  # too ambiguous to establish a unique mapping


def regions(image, snapshots, *, check=lambda: None):
    observations = [item for ram in snapshots for item in _observed(ram, check)][:128]
    if not observations:
        return []
    matches = [[] for _ in observations]
    for offset, size, data in _streams(image, check):
        for index, (ram, commands, loads, vertices, triangles) in enumerate(observations):
            for base in _match(data, ram, loads):
                if mwo_graphics._geometry(commands, data, base, 0, len(commands)):
                    matches[index].append((offset, size, data, base))
    found = {}
    for (ram, commands, loads, vertices, triangles), hits in zip(observations, matches):
        if len(hits) != 1:
            continue
        offset, size, data, base = hits[0]
        asset = found.setdefault(offset, dict(offset=offset, size=size, kind='3d model', media='model', layout=LAYOUT,
                          label='Runtime-backed zlib models', confidence='validated', vertices=0, triangles=0,
                          meshes=[], digest=hashlib.sha256(data).hexdigest(),
                          preview_settings=dict(source='rom', format='auto', offset=offset),
                          reason='A task-reached list loads vertices from one checksum-validated stream; every vertex matches except runtime alpha.'))
        if not any(item['commands'] == commands.hex() for item in asset['meshes']) and len(asset['meshes']) < 128:
            asset['meshes'].append(dict(name=f"Mesh {len(asset['meshes'])+1}", commands=commands.hex(), base=base,
                                        vertices=vertices, triangles=triangles))
            asset['vertices'] += vertices
            asset['triangles'] += triangles
    return list(found.values())


def preview(image, asset, selection):
    offset, size = asset['offset'], asset['size']
    if not 0 <= offset <= len(image)-size or size > _MAX_BYTES:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    try:
        decoder = zlib.decompressobj()
        data = decoder.decompress(image[offset:offset+size], _MAX_BYTES+1)
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        commands = bytes.fromhex(mesh['commands'])
    except (zlib.error, KeyError, ValueError, TypeError):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.') from None
    if not decoder.eof or decoder.unused_data or len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != asset['digest']:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    parsed = mwo_graphics._geometry(commands, data, mesh['base'], 0, len(commands))
    if not parsed:
        raise formats.AssetError('The captured geometry changed. Scan ROM Explorer again.')
    combined, start, _ = parsed
    result = display_meshes.preview(combined, dict(offset=start, size=len(commands), label=asset['label'],
        address_maps=[(128, -mesh['base'])], preview_settings=asset['preview_settings']), {})
    result['note'] = 'Local captured geometry; runtime alpha, scene placement, materials and animation are separate.'
    return result
