"""Task-reached meshes whose captured positions match a loaded EDL resource."""
import hashlib
import struct

from .. import formats
from . import edl, runtime_zip_models, runtime_zlib_models

LAYOUT = 'runtime-edl-model'
_MAX_MESHES = 128


def observations(snapshots, check):
    return [item for ram in snapshots for item in runtime_zlib_models._observed(ram, check)][:128]


def task_observations(snapshots, check):
    """Retain task-reached triangles separately for each captured RAM state."""
    from . import runtime_rnc_chunk_models
    result = []
    for ram in snapshots:
        groups = runtime_rnc_chunk_models.observations([ram], check)
        points = {vertex[:6] for group in groups for face in group for vertex in face}
        result.append((ram, groups, points))
    return result


def task_meshes(data, observed, check):
    """Match generated vertices to unique positions in the loaded resource."""
    if len(data) < 128:
        return []
    found, seen = [], set()
    for ram, groups, points in observed:
        # Most compressed resources are unrelated to these tasks. Search each
        # unique point once before walking the (often much larger) face lists.
        positions = {}
        for point in points:
            at = data.find(point)
            if at >= 0 and data.find(point, at+1) < 0:
                positions[point] = at
        if len(positions) < 4:
            continue
        for number, group in enumerate(groups):
            if not number % 16:
                check()
            source, faces, indices = [], [], {}
            for face in group:
                offsets = []
                for vertex in face:
                    point = vertex[:6]
                    offsets.append(positions.get(point, -1))
                if any(at < 0 for at in offsets):
                    continue
                triangle = []
                for at in offsets:
                    if at not in indices:
                        indices[at] = len(source)
                        source.append(at)
                    triangle.append(indices[at])
                if len(set(triangle)) == 3:
                    faces.append(triangle)
                if len(faces) >= 8192:
                    break
            if len(source) < 4 or len(faces) < 3:
                continue
            points = [struct.unpack_from('>3h', data, at) for at in source]
            if not runtime_zip_models._nonplanar(points):
                continue
            anchor = max(0, min(source[0], len(data)-128))
            chunk = data[anchor:anchor+128]
            loc = ram.find(chunk) if len(set(chunk)) >= 16 else -1
            if loc < 0 or ram.find(chunk, loc+1) >= 0:
                continue
            base = loc-anchor
            if any(base+at < 0 or base+at+6 > len(ram) or ram[base+at:base+at+6] != data[at:at+6]
                   for at in source):
                continue
            key = tuple(source), tuple(tuple(face) for face in faces)
            if key in seen:
                continue
            seen.add(key)
            found.append(dict(name=f'Mesh {len(found)+1}', source=source, faces=faces,
                              vertices=len(source), triangles=len(faces)))
            if len(found) >= _MAX_MESHES:
                return found
    return found


def meshes(data, observed, check):
    found = []
    for number, (ram, commands, loads, _, _) in enumerate(observed):
        if not number % 16:
            check()
        points = []
        for address, count in loads:
            points.extend(struct.unpack_from('>3h', ram, address+16*i) for i in range(count))
        if len(points) < 4 or len(points) > 4096:
            continue
        offsets = []
        for point in points:
            raw = struct.pack('>3h', *point)
            at = data.find(raw)
            if at < 0 or data.find(raw, at+1) >= 0:
                break
            offsets.append(at)
        else:
            # Prove the same decoded resource is present in RAM, not merely
            # six-byte coordinates coincidentally shared by similar models.
            anchor = max(0, min(offsets[0], len(data)-128))
            chunk = data[anchor:anchor+128]
            loc = ram.find(chunk) if len(chunk) == 128 and len(set(chunk)) >= 16 else -1
            if loc < 0 or ram.find(chunk, loc+1) >= 0:
                continue
            base = loc-anchor
            if any(base+at < 0 or base+at+6 > len(ram) or ram[base+at:base+at+6] != data[at:at+6]
                   for at in offsets):
                continue
            # The geometry parser has already validated this closed, reached
            # list; repeat it here to preserve its vertex order and faces.
            from . import display_meshes
            first = ram.find(commands)
            if first < 0 or first % 8:
                continue
            parsed = display_meshes.geometry(ram, first, first+len(commands), {128: 0})
            if not parsed or len(parsed[2]) < 3 or not runtime_zip_models._nonplanar(parsed[1]):
                continue
            actual = [struct.pack('>3h', *p) for p in parsed[1]]
            source = [data.find(p) for p in actual]
            if any(at < 0 or data.find(raw, at+1) >= 0 for at, raw in zip(source, actual)):
                continue
            key = (tuple(source), tuple(parsed[2]))
            if any(item['_key'] == key for item in found):
                continue
            found.append(dict(_key=key, source=source, faces=parsed[2],
                              vertices=len(source), triangles=len(parsed[2])))
            if len(found) >= _MAX_MESHES:
                break
    for index, item in enumerate(found):
        item.pop('_key')
        item['name'] = f'Mesh {index+1}'
    return found


def preview(image, asset, selection):
    info = edl.header(image, asset['offset'])
    if not info or info[1] != asset['size']:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    data = edl.unpack(image, asset['offset'])
    if hashlib.sha256(data).hexdigest() != asset['digest']:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    mesh = asset['meshes'][index]
    try:
        source, faces = mesh['source'], mesh['faces']
        if not 4 <= len(source) <= 4096 or not 3 <= len(faces) <= 16384:
            raise ValueError
        vertices = [struct.unpack_from('>3h', data, at) for at in source if 0 <= at <= len(data)-6]
        if len(vertices) != len(source) or any(len(f) != 3 or any(not 0 <= i < len(vertices) for i in f) for f in faces):
            raise ValueError
    except (KeyError, TypeError, ValueError, struct.error):
        raise formats.AssetError('The captured geometry changed. Scan ROM Explorer again.') from None
    edges = sorted({tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)})
    surfaces = [dict(indices=face, uv=[[0, 0]]*3, colors=[[255, 255, 255, 255]]*3, material=0) for face in faces]
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=edges, points=list(range(len(vertices))),
                surfaces=surfaces, materials=[], details=dict(format='Captured EDL geometry', vertices=len(vertices), triangles=len(faces)),
                note='Captured local triangles and stored positions; generated attributes, placement, materials and animation are separate.',
                settings=dict(format='auto', source='rom', offset=asset['offset'], mesh=index))
