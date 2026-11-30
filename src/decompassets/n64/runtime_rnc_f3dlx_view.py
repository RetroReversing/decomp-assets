"""View-space F3DLX meshes backed by complete vertices in checked RNC resources."""
import hashlib
import math
import struct

from .. import formats, rnc
from . import display_lists, runtime_rnc_chunk_models, runtime_task_textures, runtime_zip_models

LAYOUT = 'runtime-rnc-f3dlx-view'
_MAX_RESOURCE = 2 * 1024 * 1024
_MAX_EXPANDED = 512 * 1024 * 1024
_MAX_GROUPS = 256
_MAX_FACES = 8192
_MAX_TOTAL_FACES = 16384
_MAX_SOURCES = 16
_MAX_RESOURCES = 128
_MAX_MATRIX = 1000000


def _matrix(ram, address):
    if address < 0 or address + 64 > len(ram) or address % 8:
        return None
    matrix = tuple(struct.unpack_from('>h', ram, address+i*2)[0]
                   + struct.unpack_from('>H', ram, address+32+i*2)[0]/65536 for i in range(16))
    return matrix if _affine(matrix) else None


def _affine(matrix):
    return (len(matrix) == 16 and all(isinstance(x, (int, float)) and math.isfinite(x) and abs(x) <= _MAX_MATRIX
                                      for x in matrix)
            and all(abs(matrix[i]) < 1e-8 for i in (3, 7, 11)) and abs(matrix[15]-1) < 1e-8)


def _multiply(a, b):
    result = tuple(sum(a[4*i+k]*b[4*k+j] for k in range(4)) for i in range(4) for j in range(4))
    return result if _affine(result) else None


def _point(vertex, matrix):
    x, y, z = struct.unpack_from('>hhh', vertex)
    return tuple(x*matrix[i]+y*matrix[4+i]+z*matrix[8+i]+matrix[12+i] for i in range(3))


def observations(snapshots, *, check=lambda: None):
    """Capture groups with triangles that combine different model-view matrices."""
    groups, total_faces = [], 0
    for ram in snapshots:
        at = 0
        while (at := ram.find(b'\0\0\0\1', at)) >= 0:
            check()
            info = runtime_task_textures._task_info(ram, at)
            at += 4
            if not info or info[1] != 1:
                continue
            trace = runtime_task_textures._trace_f3dex1(ram, info[0], check, resolve_vertices=True)
            if not trace:
                continue
            segments, matrices, cache, faces = [None]*16, [None], {}, []
            valid = True

            def flush():
                nonlocal faces, valid, total_faces
                if valid and len(faces) >= 3 and len({m for face in faces for _, m in face}) > 1:
                    groups.append(faces)
                    total_faces += len(faces)
                faces, valid = [], True

            for index, (word, pointer) in enumerate(struct.iter_unpack('>II', trace)):
                if not index % 256:
                    check()
                op = word >> 24
                if op == 0xbc and word & 255 == 6:
                    slot = ((word >> 8) & 0xffff)//4
                    if slot < 16:
                        segments[slot] = pointer & 0x1fffffff
                elif op == 1:
                    flush()
                    flags = (word >> 16) & 255
                    if flags & 1:  # Projection is excluded from a view-space mesh.
                        continue
                    slot = pointer >> 24
                    address = ((pointer & 0x1fffffff) if slot in (0x80, 0xa0) else
                               segments[slot]+(pointer & 0xffffff)
                               if slot < 16 and segments[slot] is not None else -1)
                    loaded = _matrix(ram, address)
                    if flags & ~7 or loaded is None or flags & 4 and len(matrices) >= 10:
                        matrices = [None]
                        continue
                    if flags & 4:
                        matrices.append(matrices[-1])
                    matrices[-1] = loaded if flags & 2 else _multiply(loaded, matrices[-1]) if matrices[-1] else None
                elif op == 0xbd:
                    flush()
                    if len(matrices) > 1:
                        matrices.pop()
                    else:
                        matrices = [None]
                elif op == 3 and 0x9e <= ((word >> 16) & 255) <= 0xa4:
                    flush()
                    matrices = [None]  # A forced combined matrix cannot prove model-view coordinates.
                elif op in (0xb0, 0xbe):
                    # Conditional execution depends on RSP state; the flattened
                    # list alone cannot show which branch actually drew.
                    faces, valid = [], False
                    break
                elif op == 0xb2:
                    # A modified cached vertex no longer has its original position.
                    flush()
                    cache.pop((word & 0xffff)//2, None)
                elif op == 4:
                    count, first, address = display_lists._vertex_count(word), (word >> 17) & 127, pointer & 0xffffff
                    if not count or first+count > 32 or pointer >> 24 != 0x80 or address+count*16 > len(ram):
                        cache.clear()
                        valid = False
                        continue
                    for i in range(count):
                        cache[first+i] = (bytes(ram[address+16*i:address+16*(i+1)]), matrices[-1])
                elif op in (0xb1, 0xb5, 0xbf):
                    if op != 0xb5 and pointer >> 24 or op == 0xbf and word & 0xffffff:
                        valid = False
                        continue
                    if op == 0xb5:
                        v0, v1, v2, v3 = ((pointer >> shift) & 255 for shift in (24, 16, 8, 0))
                        triangles = ((v0, v1, v2), (v0, v2, v3))
                    else:
                        triangles = [tuple((triangle >> shift) & 255 for shift in (16, 8, 0))
                                     for triangle in ((word, pointer) if op == 0xb1 else (pointer,))]
                    for slots in triangles:
                        if any(slot % 2 or slot//2 not in cache or cache[slot//2][1] is None for slot in slots):
                            valid = False
                        elif len(faces) < _MAX_FACES:
                            faces.append(tuple(cache[slot//2] for slot in slots))
                        else:
                            valid = False
                if len(groups) >= _MAX_GROUPS or total_faces >= _MAX_TOTAL_FACES:
                    return groups[:_MAX_GROUPS]
            flush()
            if len(groups) >= _MAX_GROUPS or total_faces >= _MAX_TOTAL_FACES:
                return groups[:_MAX_GROUPS]
    return groups


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    candidates = []
    for group in observations(snapshots, check=check):
        vertices, indices, faces = [], {}, []
        for face in group:
            row = []
            for vertex in face:
                if vertex not in indices:
                    indices[vertex] = len(vertices)
                    vertices.append(vertex)
                row.append(indices[vertex])
            if len(set(row)) == 3:
                faces.append(row)
        if len(faces) >= 3 and runtime_zip_models._nonplanar([_point(*v) for v in vertices]):
            candidates.append((vertices, faces))
    if not candidates:
        return []
    wanted = {vertex for vertices, _ in candidates for vertex, _ in vertices}
    matches, resources = [[] for _ in candidates], {}
    pos = expanded = checked = 0
    while (pos := image.find(b'RNC\x01', pos)) >= 0:
        check()
        start = pos
        pos += 4
        if start+18 > len(image):
            continue
        size, packed = struct.unpack_from('>II', image, start+4)
        if not 0 < size <= _MAX_RESOURCE or not 0 < packed <= _MAX_RESOURCE or start+18+packed > len(image):
            continue
        expanded += size
        if expanded > _MAX_EXPANDED:
            return []
        try:
            raw, used = rnc.unpack_at(image, start, max_output=_MAX_RESOURCE, max_packed=_MAX_RESOURCE)
        except rnc.RncError:
            continue
        checked += 1
        if not checked % 128:
            progress(dict(phase='Checking transformed model sources', done=start, total=len(image)))
        present = runtime_rnc_chunk_models._present_vertices(raw, wanted, check)
        for i, (vertices, _) in enumerate(candidates):
            if matches[i] is not None and all(vertex in present for vertex, _ in vertices):
                matches[i].append(start)
                if len(matches[i]) > _MAX_SOURCES:
                    matches[i] = None
        resources[start] = used, hashlib.sha256(raw).hexdigest()
    by_source = {}
    for (vertices, faces), sources in zip(candidates, matches):
        if sources is None:
            continue
        data = b''.join(vertex for vertex, _ in vertices).hex()
        matrices = [matrix for _, matrix in vertices]
        key = data, tuple(matrices), tuple(tuple(face) for face in faces)
        for source in sources:
            meshes = by_source.setdefault(source, [])
            if any(mesh['_key'] == key for mesh in meshes):
                continue
            meshes.append(dict(_key=key, name=f'Mesh {len(meshes)+1}', data=data, matrices=matrices,
                               faces=faces, vertices=len(vertices), triangles=len(faces), source_count=len(sources)))
            if len(meshes) > _MAX_GROUPS or len(by_source) > _MAX_RESOURCES:
                return []
    result = []
    for source, meshes in by_source.items():
        for mesh in meshes:
            del mesh['_key']
        size, digest = resources[source]
        result.append(dict(offset=source, size=size, kind='3d model', media='model', layout=LAYOUT,
                           label='Captured view-space RNC geometry', confidence='validated', digest=digest,
                           meshes=meshes, vertices=sum(m['vertices'] for m in meshes),
                           triangles=sum(m['triangles'] for m in meshes),
                           preview_settings=dict(source='rom', format='auto', offset=source),
                           reason='Every captured vertex occurs in this checked RNC resource; its captured '
                                  'model-view matrix places it in the observed scene.'))
    return result


def preview(image, asset, selection):
    try:
        raw, used = rnc.unpack_at(image, asset['offset'], max_output=_MAX_RESOURCE, max_packed=_MAX_RESOURCE)
        if used != asset['size'] or hashlib.sha256(raw).hexdigest() != asset['digest']:
            raise ValueError
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        data = bytes.fromhex(mesh['data'])
        matrices = mesh['matrices']
        if len(data) % 16 or len(data) > _MAX_FACES*3*16 or len(matrices) != len(data)//16:
            raise ValueError
        if any(not _affine(matrix) or raw.find(data[16*i:16*(i+1)]) < 0 for i, matrix in enumerate(matrices)):
            raise ValueError
        vertices = [_point(data[16*i:16*(i+1)], matrix) for i, matrix in enumerate(matrices)]
        faces = mesh['faces']
        if len(faces) > _MAX_FACES or any(len(f) != 3 or any(type(i) is not int or not 0 <= i < len(vertices) for i in f) for f in faces):
            raise ValueError
    except (KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The captured model is invalid or changed. Scan ROM Explorer again.') from None
    edges = {tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)}
    note = 'Captured view-space geometry; materials and animation are not reconstructed.'
    if mesh.get('source_count', 1) > 1:
        note += ' The captured mesh also matches other compressed resources; its source is unknown.'
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=sorted(edges),
                points=sorted({i for face in faces for i in face}),
                surfaces=[dict(indices=face, uv=[[0, 0]]*3, colors=[[255, 255, 255, 255]]*3, material=None) for face in faces],
                materials=[], details=dict(format=asset['label'], vertices=len(vertices), triangles=len(faces)),
                note=note, settings=dict(asset['preview_settings'], mesh=index))
