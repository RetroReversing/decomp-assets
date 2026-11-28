"""Local geometry backed by captured graphics batches and checked ERZ blocks."""

import struct

from .. import formats
from . import display_meshes, runtime_zip_models

LAYOUT = 'runtime-erz-model'
MAX_MESHES = 512


def meshes(data, batches, check=lambda: None):
    found = []
    seen = set()
    for number, (vertex, commands) in enumerate(batches):
        if not number % 128:
            check()
        offset = data.find(vertex)
        if offset < 0 or data.find(vertex, offset+1) >= 0:
            continue
        combined, start = runtime_zip_models._combined(data, commands, offset)
        parsed = display_meshes.geometry(combined, start, len(combined), {128: 0}, vertex_flag_mask=0xffff)
        if not parsed or len(parsed[2]) < 3:
            continue
        points = [parsed[1][i] for i in sorted({i for face in parsed[2] for i in face})]
        if not runtime_zip_models._nonplanar(points):
            continue
        key = offset, commands[:4]+commands[8:]
        if key in seen:
            continue
        seen.add(key)
        normalized = bytearray(commands)
        struct.pack_into('>I', normalized, 4, 0x80000000 | offset)
        found.append(dict(name=f'Mesh {len(found)+1}', vertex_offset=offset, commands=normalized.hex(),
                          vertices=len(parsed[1]), triangles=len(parsed[2])))
        if len(found) >= MAX_MESHES:
            break
    return found


def preview(image, asset, selection):
    from . import runtime_packed_graphics
    start, size = asset['offset'], asset['size']
    if start < 0 or size <= 0 or start+size > len(image):
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    packed = runtime_packed_graphics.unpack_erz(image[start:start+size])
    if not packed or packed[1] != size:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    item = asset['meshes'][index]
    try:
        commands = bytes.fromhex(item['commands'])
    except (KeyError, ValueError, TypeError):
        raise formats.AssetError('The captured mesh commands changed. Scan ROM Explorer again.') from None
    combined, at = runtime_zip_models._combined(packed[0], commands, item['vertex_offset'])
    settings = dict(source='rom', format='auto', offset=start, mesh=index)
    result = display_meshes.preview(combined, dict(offset=at, size=len(combined)-at,
        label=asset['label'], address_maps=[(128, 0)], preview_settings=settings), {}, vertex_flag_mask=0xffff)
    result['note'] = 'One captured local mesh batch; scene placement, materials and animation are separate.'
    return result
