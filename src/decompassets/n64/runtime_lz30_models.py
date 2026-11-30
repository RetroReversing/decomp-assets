"""Local mesh batches tied to packed vertices in flagged compressed resources."""

import hashlib
import struct

from .. import formats
from . import display_lists, display_meshes, lz30, runtime_task_textures, runtime_zip_models

LAYOUT = 'runtime-lz30-model'
_MAX_EXPANDED = 512*1024*1024


def _packed(vertices):
    """Invert the observed eight-byte position and scaled texture-coordinate layout."""
    packed = bytearray()
    for at in range(0, len(vertices), 16):
        s, t = struct.unpack_from('>HH', vertices, at+8)
        if s & 63 or t & 63 or s > 0x3fc0 or t > 0x3fc0:
            return None
        packed.extend(vertices[at:at+6])
        packed.extend((t >> 6, s >> 6))
    return bytes(packed)


def observations(snapshots, *, check=lambda: None):
    """Keep only nonplanar batches whose captured triangle slots resolve."""
    found = {}
    for ram in snapshots:
        at = 0
        while (at := ram.find(b'\0\0\0\1', at)) >= 0:
            check()
            task = at
            at += 4
            start = runtime_task_textures._task(ram, task)
            if start is None or not (trace := runtime_task_textures._trace(ram, start, check)):
                continue
            for pos in range(0, len(trace)-16, 8):
                word, pointer = struct.unpack_from('>II', trace, pos)
                if word >> 24 != 1 or pointer >> 24 != 0x80:
                    continue
                count = display_lists._vertex_count(word)
                offset = pointer & 0xffffff
                if count < 4 or offset+count*16 > len(ram):
                    continue
                end = pos+8
                while end+8 <= len(trace) and end-pos <= 1024 and trace[end] in (5, 6):
                    end += 8
                if end == pos+8:
                    continue
                vertices = bytes(ram[offset:offset+count*16])
                packed = _packed(vertices)
                if packed is None or len(set(packed)) < 8:
                    continue
                commands = bytes(trace[pos:end])
                combined, entry = runtime_zip_models._combined(vertices, commands, 0)
                parsed = display_meshes.geometry(combined, entry, len(combined), {128: 0}, vertex_flag_mask=0xffff)
                if (not parsed or len(parsed[2]) < 3 or not runtime_zip_models._nonplanar(
                        [parsed[1][i] for i in sorted({i for face in parsed[2] for i in face})])):
                    continue
                colors = b''.join(vertices[i+12:i+16] for i in range(0, len(vertices), 16))
                normalized = bytearray(commands)
                struct.pack_into('>I', normalized, 4, 0x80000000)
                key = packed, colors, bytes(normalized)
                found[key] = (packed, colors, bytes(normalized), len(parsed[1]), len(parsed[2]))
    return list(found.values())


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    candidates = observations(snapshots, check=check)
    if not candidates:
        return []
    descriptors = lz30.descriptors(image, check=check)
    matches = [[] for _ in candidates]
    expanded = 0
    for number, (start, end) in enumerate(descriptors):
        check()
        if not number % 32:
            progress(dict(phase='Checking captured packed meshes', done=number, total=len(descriptors)))
        try:
            data, used = lz30.decode(memoryview(image)[start:end], check=check)
        except formats.AssetError:
            continue
        expanded += len(data)
        if expanded > _MAX_EXPANDED:
            # An unfinished search cannot establish a unique source.
            return []
        for index, (packed, _, _, _, _) in enumerate(candidates):
            offset = data.find(packed)
            if offset < 0:
                continue
            matches[index].append((start, used, offset))
            if data.find(packed, offset+1) >= 0:
                matches[index].append((start, used, offset))
    found = {}
    for candidate, sources in zip(candidates, matches):
        if len(sources) != 1:
            continue
        packed, colors, commands, vertices, triangles = candidate
        start, used, offset = sources[0]
        asset = found.setdefault(start, dict(offset=start, size=used, kind='3d model', media='model',
            layout=LAYOUT, confidence='validated', label='Captured local mesh · packed vertices',
            digest=hashlib.sha256(image[start:start+used]).hexdigest(), meshes=[], vertices=0, triangles=0,
            preview_settings=dict(source='rom', format='auto', offset=start),
            reason='Packed positions and texture coordinates match one recognized decoded resource; triangle commands and vertex colors were captured at runtime.'))
        asset['meshes'].append(dict(name=f'Batch {len(asset["meshes"])+1}', offset=offset,
                                    count=len(packed)//8, colors=colors.hex(), commands=commands.hex(),
                                    vertices=vertices, triangles=triangles))
        asset['vertices'] += vertices
        asset['triangles'] += triangles
    return list(found.values())


def preview(image, asset, selection):
    start, size = asset.get('offset'), asset.get('size')
    if (type(start) is not int or type(size) is not int or not 0 <= start < start+size <= len(image)
            or hashlib.sha256(image[start:start+size]).hexdigest() != asset.get('digest')):
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    data, used = lz30.decode(memoryview(image)[start:start+size])
    meshes = asset.get('meshes')
    if used != size or not isinstance(meshes, list) or not meshes:
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(meshes)-1)
    try:
        item = meshes[index]
        offset, count = item['offset'], item['count']
        colors, commands = bytes.fromhex(item['colors']), bytes.fromhex(item['commands'])
        if (type(offset) is not int or type(count) is not int or not 4 <= count <= 64
                or not 0 <= offset <= len(data)-count*8 or len(colors) != count*4
                or not 16 <= len(commands) <= 1024 or len(commands) % 8 or commands[0] != 1
                or any(commands[i] not in (5, 6) for i in range(8, len(commands), 8))):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise formats.AssetError('The captured mesh settings changed. Scan ROM Explorer again.') from None
    vertices = bytearray()
    for i in range(count):
        part = data[offset+i*8:offset+i*8+8]
        vertices.extend(part[:6]+b'\0\0'+struct.pack('>HH', part[7]*64, part[6]*64)+colors[i*4:i*4+4])
    combined, entry = runtime_zip_models._combined(bytes(vertices), commands, 0)
    result = display_meshes.preview(combined, dict(offset=entry, size=len(combined)-entry,
        label=asset['label'], address_maps=[(128, 0)], preview_settings=dict(asset['preview_settings'], mesh=index)),
        {}, vertex_flag_mask=0xffff)
    result['note'] = 'One captured local batch; colors are from runtime, and scene placement, materials and animation are not reconstructed.'
    return result
