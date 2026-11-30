"""Captured F3DLX meshes corroborated by complete RNC method-1 resources."""
import hashlib
import struct

from .. import formats, rnc
from . import display_lists, runtime_rnc_chunk_models, runtime_task_textures, runtime_zip_models

LAYOUT = 'runtime-rnc-f3dlx-model'
_MAX_RESOURCE = 2 * 1024 * 1024
_MAX_EXPANDED = 512 * 1024 * 1024
_MAX_GROUPS = 256
_MAX_FACES = 8192
_MAX_TOTAL_FACES = 16384
_MAX_SOURCES = 16
_MAX_RESOURCES = 128


def observations(snapshots, *, check=lambda: None):
    """Retain complete matrix-local triangle groups reached by F3DEX 1.x tasks."""
    groups = []
    total_faces = 0
    for ram in snapshots:
        at = 0
        while (at := ram.find(b'\0\0\0\1', at)) >= 0:
            check()
            info = runtime_task_textures._task_info(ram, at)
            at += 4
            if not info or info[1] != 1:
                continue
            commands = runtime_task_textures._trace_f3dex1(ram, info[0], check, resolve_vertices=True)
            if not commands:
                continue
            cache, faces = {}, []
            generation, face_generation = 0, None
            lighting, fog = None, None
            valid = True

            def flush():
                nonlocal faces, valid, total_faces, face_generation
                if valid and len(faces) >= 3:
                    groups.append(faces)
                    total_faces += len(faces)
                faces, valid, face_generation = [], True, None

            for index, (word, pointer) in enumerate(struct.iter_unpack('>II', commands)):
                if not index % 256:
                    check()
                op = word >> 24
                if op in (0xb6, 0xb7):
                    if pointer & 0x20000:
                        lighting = op == 0xb7
                    if pointer & 0x10000:
                        fog = op == 0xb7
                elif op in (0xb0, 0xbe):
                    faces, valid = [], False
                    break  # The flattened list cannot establish conditional execution.
                elif op == 0xb2:
                    flush()
                    cache.pop((word & 0xffff)//2, None)
                elif op == 3 and 0x9e <= ((word >> 16) & 255) <= 0xa4:
                    flush()
                    generation += 1  # A forced combined matrix changes vertex coordinates.
                elif op in (1, 0xbd):
                    flush()  # Matrix changes do not clear the RSP vertex cache.
                    generation += 1
                elif op == 4:
                    count = display_lists._vertex_count(word)
                    first, address = (word >> 17) & 127, pointer & 0xffffff
                    if (not count or first + count > 32 or pointer >> 24 != 0x80
                            or address + 16 * count > len(ram)):
                        cache.clear()
                        valid = False
                        continue
                    for i in range(count):
                        cache[first+i] = (bytes(ram[address+16*i:address+16*(i+1)]), generation,
                                          lighting is False and fog is False)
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
                        if any(slot % 2 or slot//2 not in cache for slot in slots):
                            valid = False
                        elif len(faces) < _MAX_FACES:
                            vertices = [cache[slot//2] for slot in slots]
                            versions = {vertex[1] for vertex in vertices}
                            if len(versions) != 1 or face_generation is not None and face_generation not in versions:
                                # Raw coordinates from different matrices are not a single local mesh.
                                valid = False
                                continue
                            face_generation = next(iter(versions))
                            faces.append(tuple((vertex[0], vertex[2]) for vertex in vertices))
                        else:
                            valid = False
                if len(groups) >= _MAX_GROUPS or total_faces >= _MAX_TOTAL_FACES:
                    return groups[:_MAX_GROUPS]
            flush()
            if len(groups) >= _MAX_GROUPS or total_faces >= _MAX_TOTAL_FACES:
                return groups[:_MAX_GROUPS]
    return groups


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    groups = observations(snapshots, check=check)
    candidates = []
    for group in groups:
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
        points = [struct.unpack_from('>3h', vertex) for vertex, _ in vertices]
        if len(faces) < 3 or not runtime_zip_models._nonplanar(points):
            continue
        candidates.append((vertices, faces))
    if not candidates:
        return []
    matches = [[] for _ in candidates]
    wanted = {vertex for vertices, _ in candidates for vertex, _ in vertices}
    pos = expanded = checked = 0
    resources = {}
    while (pos := image.find(b'RNC\x01', pos)) >= 0:
        check()
        start = pos
        pos += 4
        if start + 18 > len(image):
            continue
        size, packed = struct.unpack_from('>II', image, start+4)
        if not 0 < size <= _MAX_RESOURCE or not 0 < packed <= _MAX_RESOURCE or start+18+packed > len(image):
            continue
        expanded += size
        if expanded > _MAX_EXPANDED:
            return []  # An incomplete search cannot establish source ambiguity.
        try:
            raw, used = rnc.unpack_at(image, start, max_output=_MAX_RESOURCE, max_packed=_MAX_RESOURCE)
        except rnc.RncError:
            continue
        checked += 1
        if not checked % 128:
            progress(dict(phase='Checking compressed model sources', done=start, total=len(image)))
        present = runtime_rnc_chunk_models._present_vertices(raw, wanted, check)
        for i, (vertices, _) in enumerate(candidates):
            if matches[i] is not None and all(vertex in present for vertex, _ in vertices):
                matches[i].append(start)
                if len(matches[i]) > _MAX_SOURCES:
                    # The source list for this mesh is incomplete, but other
                    # meshes can still have a fully enumerated source set.
                    matches[i] = None
        resources[start] = (used, hashlib.sha256(raw).hexdigest())
    by_source = {}
    for (vertices, faces), sources in zip(candidates, matches):
        if sources is None:
            continue
        for source in sources:
            meshes = by_source.setdefault(source, [])
            key = (b''.join(vertex for vertex, _ in vertices).hex(), tuple(flag for _, flag in vertices),
                   tuple(tuple(face) for face in faces))
            if any(mesh['_key'] == key for mesh in meshes):
                continue
            meshes.append(dict(_key=key, name=f'Mesh {len(meshes)+1}', data=key[0], color_flags=key[1], faces=faces,
                               vertices=len(vertices), triangles=len(faces), source_count=len(sources)))
            if len(meshes) > _MAX_GROUPS or len(by_source) > _MAX_RESOURCES:
                return []
    result = []
    for start, meshes in by_source.items():
        for mesh in meshes:
            del mesh['_key']
        used, digest = resources[start]
        result.append(dict(offset=start, size=used, kind='3d model', media='model', layout=LAYOUT,
                           label='Runtime-backed RNC geometry', confidence='validated', digest=digest, capture_schema=2,
                           meshes=meshes, vertices=sum(m['vertices'] for m in meshes),
                           triangles=sum(m['triangles'] for m in meshes),
                           preview_settings=dict(source='rom', format='auto', offset=start),
                           reason='Every vertex in each captured mesh occurs in this checksum-validated resource; '
                                  'some meshes also match other resources.'))
    return result


def preview(image, asset, selection):
    if asset.get('capture_schema') != 2:
        raise formats.AssetError('This model needs a new scan to validate its vertex transforms. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    if 'matrices' in asset['meshes'][index]:
        from . import runtime_rnc_f3dlx_view
        return runtime_rnc_f3dlx_view.preview(image, asset, selection)
    try:
        raw, used = rnc.unpack_at(image, asset['offset'], max_output=_MAX_RESOURCE, max_packed=_MAX_RESOURCE)
        if used != asset['size'] or hashlib.sha256(raw).hexdigest() != asset['digest']:
            raise ValueError
    except (KeyError, ValueError, rnc.RncError):
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.') from None
    result = runtime_rnc_chunk_models.preview_raw(raw, asset, selection)
    index = result['settings']['mesh']
    mesh = asset['meshes'][index]
    flags = mesh.get('color_flags', [False]*mesh['vertices'])
    if len(flags) != mesh['vertices'] or any(type(flag) is not bool for flag in flags):
        raise formats.AssetError('The captured model is invalid. Scan ROM Explorer again.')
    data = bytes.fromhex(mesh['data'])
    for surface in result['surfaces']:
        surface['colors'] = [list(data[16*i+12:16*i+16]) if flags[i] else [255, 255, 255, 255]
                             for i in surface['indices']]
    if any(flags):
        result['has_vertex_colors'] = True
        result['note'] += ' Vertex colours are shown where captured lighting and fog were disabled.'
    if asset['meshes'][index].get('source_count', 1) > 1:
        result['note'] += ' The captured mesh also matches other compressed resources; its source is unknown.'
    return result
