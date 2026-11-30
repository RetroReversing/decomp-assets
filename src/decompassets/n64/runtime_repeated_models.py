"""Captured local mesh batches backed by identical cartridge vertex copies."""
import hashlib
import struct

from .. import formats
from . import display_meshes, runtime_zip_models

LAYOUT = 'runtime-repeated-model'
_MAX_COPIES = 64


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    """Keep geometry even when its captured vertex bytes have several ROM copies."""
    batches = runtime_zip_models._batches(snapshots, check)
    found = {}
    for number, (vertices, commands) in enumerate(batches):
        check()
        if number % 32 == 0:
            progress(dict(phase='Checking captured mesh copies', done=number, total=len(batches)))
        combined, start = runtime_zip_models._combined(vertices, commands, 0)
        parsed = display_meshes.geometry(combined, start, len(combined), {128: 0}, vertex_flag_mask=0xffff)
        if (not parsed or len(parsed[2]) < 3 or not runtime_zip_models._nonplanar(
                [parsed[1][i] for i in sorted({i for face in parsed[2] for i in face})])):
            continue
        offsets, at = [], image.find(vertices)
        while at >= 0 and len(offsets) <= _MAX_COPIES:
            offsets.append(at)
            at = image.find(vertices, at+1)
        if len(offsets) < 2 or len(offsets) > _MAX_COPIES:
            continue
        offset = offsets[0]
        key = offset, len(vertices)
        asset = found.setdefault(key, dict(offset=offset, size=len(vertices), kind='3d model', media='model',
            layout=LAYOUT, confidence='validated', label='Captured local mesh · repeated vertex copies',
            copies=offsets, digest=hashlib.sha256(vertices).hexdigest(), meshes=[], vertices=0, triangles=0,
            preview_settings=dict(source='rom', format='auto', offset=offset),
            reason='Captured vertices match several identical cartridge locations; the loaded copy is not identified.'))
        normalized = bytearray(commands)
        struct.pack_into('>I', normalized, 4, 0x80000000)
        encoded = normalized.hex()
        if not any(item['commands'] == encoded for item in asset['meshes']):
            asset['meshes'].append(dict(name=f'Batch {len(asset["meshes"])+1}', commands=encoded,
                                        vertices=len(parsed[1]), triangles=len(parsed[2])))
            asset['vertices'] += len(parsed[1])
            asset['triangles'] += len(parsed[2])
    return list(found.values())


def preview(image, asset, selection):
    offset, size = asset.get('offset'), asset.get('size')
    if (type(offset) is not int or type(size) is not int or not 64 <= size <= 1024 or size % 16
            or not 0 <= offset <= len(image)-size
            or hashlib.sha256(image[offset:offset+size]).hexdigest() != asset.get('digest')):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    copies = asset.get('copies')
    if (not isinstance(copies, list) or not 2 <= len(copies) <= _MAX_COPIES or copies[0] != offset
            or any(type(at) is not int or not 0 <= at <= len(image)-size
                   or image[at:at+size] != image[offset:offset+size] for at in copies)
            or len(set(copies)) != len(copies)):
        raise formats.AssetError('The captured model copies changed. Scan ROM Explorer again.')
    meshes = asset.get('meshes')
    if not isinstance(meshes, list) or not meshes:
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(meshes)-1)
    try:
        commands = bytes.fromhex(meshes[index]['commands'])
        if (not 16 <= len(commands) <= 1024 or len(commands) % 8 or commands[0] != 1
                or any(commands[i] not in (5, 6) for i in range(8, len(commands), 8))):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise formats.AssetError('The captured mesh commands changed. Scan ROM Explorer again.') from None
    combined, start = runtime_zip_models._combined(image[offset:offset+size], commands, 0)
    settings = dict(asset['preview_settings'], mesh=index)
    result = display_meshes.preview(combined, dict(offset=start, size=len(combined)-start,
        label=asset['label'], address_maps=[(128, 0)], preview_settings=settings), {}, vertex_flag_mask=0xffff)
    result['note'] = 'A captured local batch matches multiple identical cartridge copies; the loaded copy, scene placement, materials and animation are not identified.'
    result['details']['copies'] = len(asset.get('copies', []))
    return result
