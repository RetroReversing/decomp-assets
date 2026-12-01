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


def _draw_materials(ram, trace, *, formats_allowed=('ci4',)):
    """Collect fully resolved indexed tiles with reproducible sampler settings."""
    result, cache, total = {}, {}, 0
    for item in display_lists._textures(trace, dict(start=0, end=len(trace)-8), draws_only=True):
        width, height = item['width'], item['height']
        address, size, palette = item['address'], item['bytes'], item.get('palette_address', -1)
        entries = 16 if item['fmt'] == 'ci4' else 256 if item['fmt'] == 'ci8' else 0
        palette_size = entries * 2
        if (item['fmt'] not in formats_allowed or not entries or item.get('swapped') or item.get('palette_entries') != entries
                or item.get('palette_space') != 128 or item['space'] != 128
                or not 0 <= address <= len(ram)-size or not 0 <= palette <= len(ram)-palette_size
                or not 1 <= width <= 1024 or not 1 <= height <= 1024
                or size != ((width+1)//2 if entries == 16 else width)*height
                or width & (width-1) or height & (height-1)
                or item['shift_s'] or item['shift_t']):
            continue
        def wrap(mode, mask, extent):
            if mode & 2 or not mask:
                return 'clamp'
            if 1 << mask != extent:
                return None
            return 'mirror' if mode & 1 else 'repeat'
        s = wrap(item['wrap_s'], item['mask_s'], width)
        t = wrap(item['wrap_t'], item['mask_t'], height)
        if s is None or s != t:
            continue  # The shared model viewer has one wrap mode for both axes.
        identity = address, size, palette, width, height, item['palette_format'], s
        if identity not in cache:
            total += size+palette_size
            if len(cache) >= _MAX_RESOURCES or total > _MAX_RESOURCE:
                return {}  # Leave geometry visible when the material capture exceeds its budget.
            cache[identity] = (bytes(ram[address:address+size]), bytes(ram[palette:palette+palette_size]), width, height,
                               item['palette_format'], s)
        key = cache[identity]
        at = item['draw_at']
        if at in result and result[at] != key:
            result[at] = None
        else:
            result[at] = key
    return result


def observations(snapshots, *, check=lambda: None, include_materials=False, include_single=False, material_formats=None):
    """Capture mixed-matrix groups and optionally single-matrix textured groups."""
    groups, singles, total_faces, single_faces = [], [], 0, 0

    def collected():
        result, count = list(groups[:_MAX_GROUPS]), total_faces
        for group in singles:
            if len(result) >= _MAX_GROUPS or count+len(group) > _MAX_TOTAL_FACES:
                break
            result.append(group)
            count += len(group)
        return result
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
            tiles = (_draw_materials(ram, trace, formats_allowed=material_formats) if material_formats
                     else _draw_materials(ram, trace)) if include_materials else {}
            segments, matrices, cache, faces = [None]*16, [None], {}, []
            texture_scale, texture_generation, lighting, fog = None, None, None, None
            valid = True

            def flush():
                nonlocal faces, valid, total_faces, single_faces
                vertices = (vertex for face in faces for vertex in (face[0] if include_materials else face))
                mixed = len({vertex[1] for vertex in vertices}) > 1
                textured = include_single and include_materials and any(tile is not None for _, tile in faces)
                if valid and len(faces) >= 3 and mixed:
                    groups.append(faces)
                    total_faces += len(faces)
                elif (valid and len(faces) >= 3 and textured and len(singles) < _MAX_GROUPS
                      and single_faces+len(faces) <= _MAX_TOTAL_FACES):
                    singles.append(faces)
                    single_faces += len(faces)
                faces, valid = [], True

            for index, (word, pointer) in enumerate(struct.iter_unpack('>II', trace)):
                if not index % 256:
                    check()
                op = word >> 24
                if op == 0xbc and word & 255 == 6:
                    slot = ((word >> 8) & 0xffff)//4
                    if slot < 16:
                        segments[slot] = pointer & 0x1fffffff
                elif op in (0xb6, 0xb7):
                    if pointer & 0x40000:
                        texture_generation = op == 0xb7
                    if pointer & 0x20000:
                        lighting = op == 0xb7
                    if pointer & 0x10000:
                        fog = op == 0xb7
                elif op == 0xbb:
                    texture_scale = (pointer >> 16, pointer & 0xffff)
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
                        vertex = (bytes(ram[address+16*i:address+16*(i+1)]), matrices[-1])
                        cache[first+i] = (vertex + (texture_scale, texture_generation, lighting is False and fog is False)
                                          if include_materials else vertex)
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
                            face = tuple(cache[slot//2] for slot in slots)
                            if include_materials:
                                tile = tiles.get(index*8)
                                if any(vertex[2] is None or vertex[3] is not False for vertex in face):
                                    tile = None
                                faces.append((face, tile))
                            else:
                                faces.append(face)
                        else:
                            valid = False
                if len(groups) >= _MAX_GROUPS or total_faces >= _MAX_TOTAL_FACES:
                    return collected()
            flush()
            if len(groups) >= _MAX_GROUPS or total_faces >= _MAX_TOTAL_FACES:
                return collected()
    return collected()


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    candidates = []
    for group in observations(snapshots, check=check, include_materials=True, include_single=True):
        vertices, indices, faces, tiles = [], {}, [], []
        for face, tile in group:
            row = []
            for vertex in face:
                if vertex not in indices:
                    indices[vertex] = len(vertices)
                    vertices.append(vertex)
                row.append(indices[vertex])
            if len(set(row)) == 3:
                faces.append(row)
                tiles.append(tile)
        if len(faces) >= 3 and runtime_zip_models._nonplanar([_point(v[0], v[1]) for v in vertices]):
            candidates.append((vertices, faces, tiles))
    if not candidates:
        return []
    wanted = {vertex[0] for vertices, _, _ in candidates for vertex in vertices}
    wanted_tiles = {tile for _, _, tiles in candidates for tile in tiles if tile is not None}
    if len(wanted_tiles) > _MAX_RESOURCES or sum(len(tile[0]) + len(tile[1]) for tile in wanted_tiles) > _MAX_RESOURCE:
        wanted_tiles = set()
    # Exact matches and captured palette variants have separate ambiguity
    # limits, so many approximate variants cannot hide a unique exact source.
    tile_matches = {tile: [[], []] for tile in wanted_tiles}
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
        for i, (vertices, _, _) in enumerate(candidates):
            if matches[i] is not None and all(vertex[0] in present for vertex in vertices):
                matches[i].append(start)
                if len(matches[i]) > _MAX_SOURCES:
                    matches[i] = None
        for tile, variants in tile_matches.items():
            if all(found is None for found in variants):
                continue
            needle = tile[0]
            at = raw.find(needle)
            while at >= 0:
                palette = raw[at+len(needle):at+len(needle)+32]
                # Runtime palette edits are retained only when a checked source
                # has the full pixels and a substantially matching adjacent palette.
                equal = [palette[i:i+2] for i in range(0, 32, 2)
                         if len(palette) == 32 and palette[i:i+2] == tile[1][i:i+2]]
                if palette == tile[1] or len(equal) >= 8 and len(set(equal)) >= 4:
                    kind = 0 if palette == tile[1] else 1
                    found = variants[kind]
                    if found is not None:
                        found.append((start, at))
                        if len(found) > _MAX_SOURCES:
                            variants[kind] = None
                at = raw.find(needle, at+1)
        resources[start] = used, hashlib.sha256(raw).hexdigest()
    by_source = {}
    for (vertices, faces, tiles), sources in zip(candidates, matches):
        if sources is None:
            continue
        data = b''.join(vertex[0] for vertex in vertices).hex()
        matrices = [vertex[1] for vertex in vertices]
        scales = [vertex[2] if vertex[3] is False else None for vertex in vertices]
        color_flags = [vertex[4] for vertex in vertices]
        materials, material_indices, face_materials = [], {}, []
        for tile in tiles:
            variants = tile_matches.get(tile)
            # An overflow of exact sources is itself ambiguous; do not fall
            # back to a less certain palette variant in that case.
            found = variants[0] if variants and variants[0] else variants[1] if variants and variants[0] is not None else None
            if not found:
                face_materials.append(None)
                continue
            if tile not in material_indices:
                if len(materials) >= 32:
                    face_materials.append(None)
                    continue
                source, offset = found[0]
                exact = bool(variants[0])
                size, digest = resources[source]
                material_indices[tile] = len(materials)
                materials.append(dict(source=source, size=size, digest=digest, offset=offset,
                                      width=tile[2], height=tile[3], palette_format=tile[4],
                                      wrap=tile[5], source_count=len(found)))
                if not exact:
                    materials[-1]['captured_palette'] = tile[1].hex()
            face_materials.append(material_indices[tile])
        if len(set(matrices)) == 1 and not materials:
            continue  # Existing local meshes already cover untextured single-matrix geometry.
        key = data, tuple(matrices), tuple(scales), tuple(color_flags), tuple(tuple(face) for face in faces), tuple(tiles)
        for source in sources:
            meshes = by_source.setdefault(source, [])
            if any(mesh['_key'] == key for mesh in meshes):
                continue
            meshes.append(dict(_key=key, name=f'Mesh {len(meshes)+1}', data=data, matrices=matrices,
                               faces=faces, uv_scales=scales, color_flags=color_flags,
                               materials=materials, face_materials=face_materials,
                               vertices=len(vertices), triangles=len(faces), source_count=len(sources)))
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
        sources = mesh.get('materials', [])
        scales = mesh.get('uv_scales', [None]*len(vertices))
        colors = mesh.get('color_flags', [False]*len(vertices))
        face_materials = mesh.get('face_materials', [None]*len(faces))
        if (len(sources) > 32 or len(scales) != len(vertices) or len(face_materials) != len(faces)
                or len(colors) != len(vertices) or any(type(flag) is not bool for flag in colors)):
            raise ValueError
        materials, budget = [], 0
        for source in sources:
            texture, texture_used = rnc.unpack_at(image, source['source'], max_output=_MAX_RESOURCE,
                                                  max_packed=_MAX_RESOURCE)
            if texture_used != source['size'] or hashlib.sha256(texture).hexdigest() != source['digest']:
                raise ValueError
            width, height, offset = source['width'], source['height'], source['offset']
            if (type(width) is not int or type(height) is not int or type(offset) is not int
                    or not 1 <= width <= 1024 or not 1 <= height <= 1024 or offset < 0
                    or source['wrap'] not in ('clamp', 'mirror', 'repeat')):
                raise ValueError
            palette_offset = offset+(width+1)//2*height
            if 'captured_palette' in source:
                palette = bytes.fromhex(source['captured_palette'])
                if len(palette) != 32 or palette_offset+32 > len(texture):
                    raise ValueError
                original = texture[palette_offset:palette_offset+32]
                equal = [palette[i:i+2] for i in range(0, 32, 2) if palette[i:i+2] == original[i:i+2]]
                if len(equal) < 8 or len(set(equal)) < 4:
                    raise ValueError
                texture = texture + palette
                palette_offset = len(texture)-32
            options = dict(format='ci4', width=width, height=height, offset=offset,
                           palette_offset=palette_offset, palette_format=source['palette_format'])
            payload = formats.preview(texture, options)['data_url']
            budget += len(payload)
            if budget > 16*1024*1024:
                raise ValueError
            materials.append(dict(name=f'CI4 {width}×{height}', state='linked', image=payload, wrap=source['wrap']))
        surfaces = []
        for face, material in zip(faces, face_materials):
            uv = [[0, 0] for _ in face]
            if material is not None:
                if type(material) is not int or not 0 <= material < len(materials):
                    raise ValueError
                source = sources[material]
                for i, vertex in enumerate(face):
                    scale = scales[vertex]
                    if (not isinstance(scale, (list, tuple)) or len(scale) != 2
                            or any(type(s) is not int or not 0 <= s <= 65535 for s in scale)):
                        raise ValueError
                    s, t = struct.unpack_from('>hh', data, 16*vertex+8)
                    uv[i] = [s*(65536 if scale[0] == 65535 else scale[0])/(65536*32*source['width']),
                             t*(65536 if scale[1] == 65535 else scale[1])/(65536*32*source['height'])]
            surfaces.append(dict(indices=face, uv=uv,
                                 colors=[list(data[16*i+12:16*i+16]) if colors[i] else [255, 255, 255, 255]
                                         for i in face], material=material))
    except (KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The captured model is invalid or changed. Scan ROM Explorer again.') from None
    edges = {tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)}
    note = 'Captured view-space geometry; only verified texture bindings are shown. Lighting and animation are not reconstructed.'
    if mesh.get('source_count', 1) > 1:
        note += ' The captured mesh also matches other compressed resources; its source is unknown.'
    if any(source.get('source_count', 1) > 1 for source in sources):
        note += ' Some captured textures match multiple compressed resources; their sources are unknown.'
    if any('captured_palette' in source for source in sources):
        note += ' Some palette colours were captured at runtime and differ from the source resource.'
    if any(colors):
        note += ' Vertex colours are shown where captured lighting and fog were disabled.'
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=sorted(edges),
                points=sorted({i for face in faces for i in face}),
                surfaces=surfaces, materials=materials, has_vertex_colors=any(colors),
                details=dict(format=asset['label'], vertices=len(vertices), triangles=len(faces)),
                note=note, settings=dict(asset['preview_settings'], mesh=index))
