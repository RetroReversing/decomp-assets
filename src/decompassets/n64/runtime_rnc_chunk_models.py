"""Task-reached F3DEX2 geometry corroborated by chunked RNC resources."""
import hashlib
import re
import struct

from .. import formats, rnc
from . import runtime_direct_models, runtime_generated_lz_models

LAYOUT = 'runtime-rnc-chunk-model'
_MAX_TOTAL = 128 * 1024 * 1024
_MAX_RESOURCE = 4 * 1024 * 1024
_MAX_FACES = 8192


def observations(snapshots, check=lambda: None):
    groups = []
    from . import runtime_task_textures
    for ram in snapshots:
        f3dex1_roots = runtime_task_textures.f3dex1_task_roots(ram, check)
        for root in list(runtime_direct_models._tasks(ram))[:32]:
            # F3DEX1 reuses opcodes with different meanings; interpreting it
            # as F3DEX2 can fabricate triangles from matrix commands.
            if root in f3dex1_roots:
                continue
            task = bytearray(64)
            struct.pack_into('>I', task, 0, 1)
            struct.pack_into('>I', task, 48, root)
            groups.extend(runtime_generated_lz_models._batches(ram, task, check))
        groups.extend(runtime_task_textures.f3dex1_triangles(ram, check, roots=f3dex1_roots))
        if len(groups) >= 256:
            return groups[:256]
    return groups[:256]


def _present_vertices(raw, wanted, check):
    """Find exact records in one pass when repeated whole-resource searches are costly."""
    if len(raw) * len(wanted) < 2_000_000:
        return {vertex for vertex in wanted if raw.find(vertex) >= 0}
    prefixes = {vertex[:2] for vertex in wanted}
    found = set()
    for at in range(max(0, len(raw)-15)):
        if not at % 65536:
            check()
        if raw[at:at+2] in prefixes:
            vertex = raw[at:at+16]
            if vertex in wanted:
                found.add(vertex)
                if len(found) == len(wanted):
                    break
    return found


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    groups = observations(snapshots, check)
    if not groups:
        return []
    wanted = {vertex for group in groups for face in group for vertex in face}
    result, expanded = [], 0
    for match in re.finditer(rb'RNC\x81', image):
        check()
        layout = rnc.chunked(image, match.start())
        if not layout or not 0 < layout['size'] <= _MAX_RESOURCE:
            continue
        expanded += layout['size']
        if expanded > _MAX_TOTAL:
            break
        try:
            raw = rnc.unpack_chunked(image, layout, check=check)
        except rnc.RncError:
            continue
        meshes, seen = [], set()
        present = _present_vertices(raw, wanted, check)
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
                if len(faces) >= _MAX_FACES:
                    break
            points = [struct.unpack_from('>3h', vertex) for vertex in vertices]
            if len(faces) < 3 or len(vertices) < 4 or any(len({v[a] for v in points}) < 2 for a in range(3)):
                continue
            encoded = b''.join(vertices).hex()
            key = (encoded, tuple(tuple(f) for f in faces))
            if key in seen:
                continue
            seen.add(key)
            meshes.append(dict(name=f'Mesh {len(meshes)+1}', data=encoded, faces=faces,
                               vertices=len(vertices), triangles=len(faces)))
            if len(meshes) >= 128:
                break
        if meshes:
            last = layout['chunks'][-1]
            end = last[0] + last[1] + (last[1] & 1)
            result.append(dict(offset=match.start(), size=end-match.start(), kind='3d model', media='model',
                layout=LAYOUT, label='Runtime-backed RNC geometry', confidence='validated',
                digest=hashlib.sha256(raw).hexdigest(), meshes=meshes,
                vertices=sum(m['vertices'] for m in meshes), triangles=sum(m['triangles'] for m in meshes),
                preview_settings=dict(source='rom', format='auto', offset=match.start()),
                reason='Task-reached triangles use complete vertex records found in this compressed resource.'))
    return result


def preview(image, asset, selection):
    layout = rnc.chunked(image, asset['offset'])
    if not layout or layout['size'] > _MAX_RESOURCE:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    try:
        raw = rnc.unpack_chunked(image, layout)
    except rnc.RncError as error:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.') from error
    if hashlib.sha256(raw).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    return preview_raw(raw, asset, selection)


def preview_raw(raw, asset, selection):
    """Validate and render captured vertices against their decoded source."""
    try:
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        data = bytes.fromhex(mesh['data'])
        if len(data) % 16 or len(data) > _MAX_FACES * 3 * 16:
            raise ValueError
        vertices = [struct.unpack_from('>3h', data, at) for at in range(0, len(data), 16)]
        if any(raw.find(data[at:at+16]) < 0 for at in range(0, len(data), 16)):
            raise ValueError
        faces = mesh['faces']
        if len(faces) > _MAX_FACES or any(len(f) != 3 or any(type(i) is not int or not 0 <= i < len(vertices) for i in f) for f in faces):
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
