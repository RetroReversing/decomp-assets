"""Runtime-reached local meshes backed by bounded ring-LZ resources."""
import hashlib
import struct

from .. import formats
from . import display_meshes, ring12_graphics, runtime_zip_models

LAYOUT = 'runtime-ring12-model'
_MAX_MESHES = 128


def meshes(data, observed, check=lambda: None):
    """Require the task's segment mapping and every vertex byte to agree."""
    result, seen = [], set()
    for number, (ram, pc, segments, slot, address, vertices) in enumerate(observed):
        if not number % 128:
            check()
        offset = address - segments[slot]
        if offset < 0 or offset + len(vertices) > len(data) or data[offset:offset+len(vertices)] != vertices:
            continue
        end = pc + 8
        while end + 8 <= len(ram) and end - pc < 1024 and ram[end] in (0xbf, 0xb1):
            end += 8
        if end == pc + 8:
            continue
        commands = bytearray(ram[pc:end])
        struct.pack_into('>I', commands, 4, 0x80000000 | offset)
        key = bytes(commands)
        if key in seen:
            continue
        combined, start = _combined(data, commands)
        parsed = display_meshes.geometry(combined, start, len(combined), {128: 0}, vertex_flag_mask=0xffff)
        if not parsed:
            continue
        _, points, faces = parsed
        used = sorted({i for face in faces for i in face})
        if len(faces) < 3 or not runtime_zip_models._nonplanar([points[i] for i in used]):
            continue
        seen.add(key)
        result.append(dict(name=f'Mesh {len(result)+1}', commands=key.hex(),
                           vertices=len(points), triangles=len(faces)))
        if len(result) >= _MAX_MESHES:
            break
    return result


def _combined(data, commands):
    start = (len(data)+7) & ~7
    return data + bytes(start-len(data)) + commands + bytes.fromhex('b800000000000000'), start


def preview(image, asset, selection):
    start, size = asset['offset'], asset['size']
    if not 0 <= start <= len(image)-size:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    packed = image[start:start+size]
    if hashlib.sha256(packed).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    decoded = ring12_graphics.inflate(packed)
    if not decoded or decoded[1] != size:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    try:
        commands = bytes.fromhex(asset['meshes'][index]['commands'])
        if not 16 <= len(commands) <= 1024 or len(commands) % 8 or commands[0] != 4:
            raise ValueError
        if any(commands[i] not in (0xbf, 0xb1) for i in range(8, len(commands), 8)):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise formats.AssetError('The captured model commands changed. Scan ROM Explorer again.') from None
    combined, at = _combined(decoded[0], commands)
    result = display_meshes.preview(combined, dict(offset=at, size=len(combined)-at, label=asset['label'],
        address_maps=[(128, 0)], preview_settings=dict(asset['preview_settings'], mesh=index)), {}, vertex_flag_mask=0xffff)
    result['note'] = 'One runtime-captured local mesh batch; scene placement, materials and animation are separate.'
    return result
