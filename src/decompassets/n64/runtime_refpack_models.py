"""Task-reached geometry corroborated by complete RefPack vertex records."""
import hashlib
import re
import struct

from .. import formats, refpack
from . import runtime_rnc_chunk_models

LAYOUT = 'runtime-refpack-model'
_MAX_RESOURCE = 4 * 1024 * 1024
_MAX_TOTAL = 128 * 1024 * 1024
_MAX_CANDIDATES = 8192
_MAX_MESHES = 512


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    groups = runtime_rnc_chunk_models.observations(snapshots, check)
    if not groups:
        return []
    wanted = {vertex for group in groups for face in group for vertex in face}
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
        if len(present) < 4:
            continue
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
    return runtime_rnc_chunk_models.preview_raw(raw, asset, selection)
