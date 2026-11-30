"""Task-reached geometry corroborated by complete RefPack vertex records."""
import hashlib
import re
import struct

from .. import formats, refpack
from . import runtime_rnc_chunk_models

LAYOUT = 'runtime-refpack-model'
POSITION_LAYOUT = 'runtime-refpack-position-model'
_MAX_RESOURCE = 4 * 1024 * 1024
_MAX_TOTAL = 128 * 1024 * 1024
_MAX_CANDIDATES = 8192
_MAX_MESHES = 512


def _present_positions(raw, wanted, check):
    if len(raw) * len(wanted) < 2_000_000:
        return {position for position in wanted if raw.find(position) >= 0}
    prefixes = {position[:2] for position in wanted}
    found = set()
    for at in range(max(0, len(raw)-5)):
        if not at % 65536:
            check()
        if raw[at:at+2] in prefixes:
            position = raw[at:at+6]
            if position in wanted:
                found.add(position)
                if len(found) == len(wanted):
                    break
    return found


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    groups = runtime_rnc_chunk_models.observations(snapshots, check)
    if not groups:
        return []
    wanted = {vertex for group in groups for face in group for vertex in face}
    wanted_positions = {vertex[:6] for vertex in wanted}
    result, expanded, total = [], 0, 0
    for number, match in enumerate(re.finditer(rb'\x10\xfb', image)):
        if number >= _MAX_CANDIDATES:
            break
        if not number % 128:
            check()
            progress(dict(phase='Checking runtime RefPack models', done=number, total=_MAX_CANDIDATES))
        start = match.start()
        if start % 2 or start+5 > len(image):
            continue
        size = int.from_bytes(image[start+2:start+5], 'big')
        if not 64 <= size <= _MAX_RESOURCE or expanded+size > _MAX_TOTAL:
            continue
        try:
            raw, used = refpack.unpack(memoryview(image)[start:])
        except formats.AssetError:
            continue
        expanded += len(raw)
        present = runtime_rnc_chunk_models._present_vertices(raw, wanted, check)
        meshes, seen = [], set()
        for group in groups:
            vertices, faces, indices = [], [], {}
            for face in group:
                if not all(vertex in present for vertex in face):
                    continue
                face_indices = []
                for vertex in face:
                    if vertex not in indices:
                        indices[vertex] = len(vertices)
                        vertices.append(vertex)
                    face_indices.append(indices[vertex])
                if len(set(face_indices)) == 3:
                    faces.append(face_indices)
                if len(faces) >= 8192:
                    break
            points = [struct.unpack_from('>3h', vertex) for vertex in vertices]
            if len(faces) < 3 or len(vertices) < 4 or any(len({v[a] for v in points}) < 2 for a in range(3)):
                continue
            encoded = b''.join(vertices).hex()
            key = encoded, tuple(tuple(face) for face in faces)
            if key in seen:
                continue
            seen.add(key)
            meshes.append(dict(name=f'Mesh {len(meshes)+1}', data=encoded, faces=faces,
                               vertices=len(vertices), triangles=len(faces)))
            total += 1
            if len(meshes) >= 128 or total >= _MAX_MESHES:
                break
        if meshes:
            result.append(dict(offset=start, size=used, kind='3d model', media='model', layout=LAYOUT,
                               label='Runtime-backed RefPack geometry', confidence='validated',
                               digest=hashlib.sha256(raw).hexdigest(), meshes=meshes,
                               vertices=sum(m['vertices'] for m in meshes),
                               triangles=sum(m['triangles'] for m in meshes),
                               preview_settings=dict(source='rom', format='auto', offset=start),
                               reason='Task-reached triangles use complete vertex records in this compressed resource.'))
        positions = _present_positions(raw, wanted_positions, check)
        if len(positions) >= 16 and total < _MAX_MESHES:
            generated, seen = [], set()
            for group in groups:
                vertices, faces, indices = [], [], {}
                for face in group:
                    if not all(vertex[:6] in positions for vertex in face):
                        continue
                    face_indices = []
                    for vertex in face:
                        if vertex not in indices:
                            indices[vertex] = len(vertices)
                            vertices.append(vertex)
                        face_indices.append(indices[vertex])
                    if len({vertices[i][:6] for i in face_indices}) == 3:
                        faces.append(face_indices)
                    if len(faces) >= 8192:
                        break
                points = {vertex[:6] for vertex in vertices}
                decoded = [struct.unpack('>3h', vertex) for vertex in points]
                if (len({tuple(sorted(vertices[i][:6] for i in face)) for face in faces}) < 16 or len(points) < 16
                        or all(vertex in present for vertex in vertices)
                        or any(len({v[a] for v in decoded}) < 2 for a in range(3))):
                    continue
                encoded = b''.join(vertices).hex()
                key = encoded, tuple(tuple(face) for face in faces)
                if key in seen:
                    continue
                seen.add(key)
                generated.append(dict(name=f'Mesh {len(generated)+1}', data=encoded, faces=faces,
                                      vertices=len(vertices), triangles=len(faces)))
                total += 1
                if len(generated) >= 128 or total >= _MAX_MESHES:
                    break
            if generated:
                result.append(dict(offset=start, size=used, kind='3d model', media='model', layout=POSITION_LAYOUT,
                                   label='Runtime-generated RefPack geometry', confidence='validated',
                                   digest=hashlib.sha256(raw).hexdigest(), meshes=generated,
                                   vertices=sum(m['vertices'] for m in generated),
                                   triangles=sum(m['triangles'] for m in generated),
                                   preview_settings=dict(source='rom', format='auto', offset=start),
                                   reason='Captured triangles use many positions in this checked compressed resource; '
                                          'other vertex fields were generated at runtime.'))
        if total >= _MAX_MESHES:
            break
    return result


def preview(image, asset, selection):
    start, size = asset['offset'], asset['size']
    if type(start) is not int or type(size) is not int or not 0 <= start < start+size <= len(image):
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    try:
        raw, used = refpack.unpack(memoryview(image)[start:start+size])
    except formats.AssetError:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.') from None
    if used != size or len(raw) > _MAX_RESOURCE or hashlib.sha256(raw).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    if asset.get('layout') != POSITION_LAYOUT:
        return runtime_rnc_chunk_models.preview_raw(raw, asset, selection)
    try:
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        data = bytes.fromhex(mesh['data'])
        if len(data) % 16 or len(data) > 8192*3*16:
            raise ValueError
        vertices = [struct.unpack_from('>3h', data, at) for at in range(0, len(data), 16)]
        if any(raw.find(data[at:at+6]) < 0 for at in range(0, len(data), 16)):
            raise ValueError
        faces = mesh['faces']
        if (not 16 <= len(faces) <= 8192 or len(set(vertices)) < 16
                or any(len(f) != 3 or any(type(i) is not int or not 0 <= i < len(vertices) for i in f) for f in faces)
                or any(len({vertices[i] for i in face}) < 3 for face in faces)
                or len({tuple(sorted(vertices[i] for i in face)) for face in faces}) < 16):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise formats.AssetError('The captured model is invalid. Scan ROM Explorer again.') from None
    edges = {tuple(sorted((face[i], face[(i+1) % 3]))) for face in faces for i in range(3)}
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=sorted(edges),
                points=sorted({i for face in faces for i in face}),
                surfaces=[dict(indices=face, uv=[[0, 0]]*3, colors=[[255, 255, 255, 255]]*3, material=None) for face in faces],
                materials=[], details=dict(format=asset['label'], vertices=len(vertices), triangles=len(faces)),
                note='Captured local geometry; scene transforms, materials and animation are not reconstructed.',
                settings=dict(asset['preview_settings'], mesh=index))
