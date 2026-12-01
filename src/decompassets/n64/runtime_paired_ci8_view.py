"""Textured task captures backed by complete paired-resource geometry and CI8 tiles."""

import hashlib
import struct

from .. import formats
from . import paired_resources, runtime_zip_models
from . import runtime_rnc_f3dlx_view as view

LAYOUT = 'runtime-paired-ci8-view'
_MAX_TOTAL = 64 * 1024 * 1024
_MAX_RESOURCES = 1024
_MAX_SOURCES = 16
_MAX_MESHES = 256
_MAX_TOTAL_FACES = 32768


def _resources(image, assets, check):
    """Decode recognized assets and members of validated paired directories."""
    result, total = {}, 0
    directory_sources = {}
    incomplete = False
    for asset in assets:
        check()
        if asset.get('layout') not in ('paired-resource-models', 'paired-resource-textures'):
            continue
        offset, size = asset.get('offset'), asset.get('size')
        if type(offset) is not int or type(size) is not int or not 0 <= offset < offset+size <= len(image):
            continue
        codec = asset.get('codec')
        if codec not in (None, 'zlib'):
            continue
        key = (offset, size, codec)
        if key in result:
            continue
        if len(result) >= _MAX_RESOURCES:
            return {}, {}, True
        raw = paired_resources.unpack_asset(image, asset)
        if not raw:
            continue
        total += len(raw)
        if total > _MAX_TOTAL:
            return {}, {}, True
        result[key] = bytes(raw)
    # A texture need not contain its own display list: a task can load
    # pixels and a palette from a separately indexed resource.
    for directory, members in paired_resources.directories(image, check):
        for offset, size in members:
            check()
            key = (offset, size, None)
            if key in result:
                directory_sources.setdefault(key, directory)
                continue
            if len(result) >= _MAX_RESOURCES:
                incomplete = True
                break
            raw = paired_resources.unpack(image, offset, size)
            if not raw:
                continue
            total += len(raw)
            if total > _MAX_TOTAL:
                incomplete = True
                break
            result[key] = bytes(raw)
            directory_sources.setdefault(key, directory)
        if incomplete:
            break
    return result, directory_sources, incomplete


def regions(image, snapshots, assets, *, check=lambda: None, progress=lambda _: None):
    """Link captured faces only to resources containing their exact vertices and tiles."""
    layouts = {a.get('layout') for a in assets}
    if 'paired-resource-models' not in layouts:
        return []
    progress(dict(phase='Matching captured CI8 views', done=0, total=1))
    groups = view.observations(snapshots, check=check, include_materials=True, include_single=True,
                               material_formats=('ci8',))
    if not groups:
        return []
    resources, directory_sources, incomplete = _resources(image, assets, check)
    if not resources:
        return []
    model_keys = {(a.get('offset'), a.get('size'), a.get('codec')) for a in assets
                  if a.get('layout') == 'paired-resource-models'}
    texture_keys = {(a.get('offset'), a.get('size'), a.get('codec')) for a in assets
                    if a.get('layout') == 'paired-resource-textures'} | set(directory_sources)
    by_source, seen, pending = {}, set(), []
    emitted = emitted_faces = 0
    # The task tracer also bounds its groups and faces before this matcher.
    truncated = incomplete or len(groups) >= view._MAX_GROUPS or sum(map(len, groups)) >= view._MAX_TOTAL_FACES
    for group in groups:
        check()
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
        if len(faces) < 3 or not runtime_zip_models._nonplanar([view._point(v[0], v[1]) for v in vertices]):
            continue
        sources = [key for key, raw in resources.items() if key in model_keys and all(raw.find(v[0]) >= 0 for v in vertices)]
        if not 1 <= len(sources) <= _MAX_SOURCES:
            continue
        materials, material_indices, face_materials = [], {}, []
        for tile in tiles:
            if tile is None:
                face_materials.append(None)
                continue
            if tile not in material_indices:
                pixels, palette, width, height, palette_format, wrap = tile
                matches = []
                for key, raw in resources.items():
                    if key not in texture_keys:
                        continue
                    at, palette_at = raw.find(pixels), raw.find(palette)
                    if at >= 0 and palette_at >= 0:
                        # Exact bytes can have more than one source or position.
                        matches.append((key, at, palette_at))
                        if raw.find(pixels, at+1) >= 0 or raw.find(palette, palette_at+1) >= 0:
                            matches.append((key, at, palette_at))
                    if len(matches) > _MAX_SOURCES:
                        break
                if not 1 <= len(matches) <= _MAX_SOURCES or len(materials) >= 32:
                    material_indices[tile] = None
                else:
                    key, at, palette_at = matches[0]
                    material_indices[tile] = len(materials)
                    materials.append(dict(source=key[0], size=key[1], codec=key[2],
                        digest=hashlib.sha256(resources[key]).hexdigest(), offset=at, palette_offset=palette_at,
                        width=width, height=height, palette_format=palette_format, wrap=wrap,
                        source_count=len(matches), directory=directory_sources.get(key)))
            face_materials.append(material_indices[tile])
        if not materials:
            continue
        encoded = b''.join(vertex[0] for vertex in vertices).hex()
        matrices = [vertex[1] for vertex in vertices]
        scales = [vertex[2] if vertex[3] is False else None for vertex in vertices]
        colors = [vertex[4] for vertex in vertices]
        identity = (encoded, tuple(matrices), tuple(tuple(f) for f in faces), tuple(tiles),
                    tuple(scales), tuple(colors))
        if identity in seen:
            continue
        seen.add(identity)
        record = dict(data=encoded, matrices=matrices, faces=faces, uv_scales=scales, color_flags=colors,
                      materials=materials, face_materials=face_materials, vertices=len(vertices),
                      triangles=len(faces), source_count=len(sources))
        pending.append((sources, record))

    # Give each distinct captured view a place before spending the bounded
    # budget on copies for ambiguous source resources.
    for source_index in range(_MAX_SOURCES):
        for sources, record in pending:
            if source_index >= len(sources):
                continue
            key = sources[source_index]
            entries = by_source.setdefault(key, [])
            if (len(entries) >= _MAX_MESHES or emitted >= _MAX_MESHES
                    or emitted_faces + record['triangles'] > _MAX_TOTAL_FACES):
                truncated = True
                continue
            emitted += 1
            emitted_faces += record['triangles']
            entries.append(dict(name=f'Captured view {len(entries)+1}', **record))
    progress(dict(phase='Matching captured CI8 views', done=1, total=1))
    return [dict(offset=key[0], size=key[1], codec=key[2], digest=hashlib.sha256(resources[key]).hexdigest(),
                 kind='3d model', media='model', layout=LAYOUT, confidence='validated', truncated=truncated,
                 label='Captured textured view', meshes=meshes, vertices=sum(m['vertices'] for m in meshes),
                 triangles=sum(m['triangles'] for m in meshes),
                 preview_settings=dict(source='rom', format='auto', offset=key[0]),
                 reason='Captured vertices, textures and palettes match decoded paired resources; task matrices and draw state provide placement and bindings.')
            for key, meshes in by_source.items() if meshes]


def preview(image, asset, selection):
    """Recheck every source before returning task-observed textured geometry."""
    try:
        raw = paired_resources.unpack_asset(image, asset)
        if not raw or hashlib.sha256(raw).hexdigest() != asset['digest']:
            raise ValueError
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        data, matrices = bytes.fromhex(mesh['data']), mesh['matrices']
        if len(data) % 16 or len(data) > view._MAX_FACES*3*16 or len(matrices) != len(data)//16:
            raise ValueError
        if any(not view._affine(matrix) or raw.find(data[16*i:16*(i+1)]) < 0 for i, matrix in enumerate(matrices)):
            raise ValueError
        vertices = [view._point(data[16*i:16*(i+1)], matrix) for i, matrix in enumerate(matrices)]
        faces = mesh['faces']
        if len(faces) > view._MAX_FACES or any(len(f) != 3 or any(type(i) is not int or not 0 <= i < len(vertices)
                                                                   for i in f) for f in faces):
            raise ValueError
        sources, scales = mesh.get('materials', []), mesh.get('uv_scales', [])
        colors, face_materials = mesh.get('color_flags', []), mesh.get('face_materials', [])
        if (len(sources) > 32 or len(scales) != len(vertices) or len(colors) != len(vertices)
                or len(face_materials) != len(faces) or any(type(flag) is not bool for flag in colors)):
            raise ValueError
        materials, budget = [], 0
        for source in sources:
            directory = source.get('directory')
            if directory is not None and (type(directory) is not int or not any(
                    start == directory and (source['source'], source['size']) in members
                    for start, members in paired_resources.directories(image, lambda: None))):
                raise ValueError
            texture = paired_resources.unpack_asset(image, dict(offset=source['source'], size=source['size'],
                                                                 codec=source.get('codec')))
            if not texture or hashlib.sha256(texture).hexdigest() != source['digest']:
                raise ValueError
            width, height, offset, palette = (source[k] for k in ('width', 'height', 'offset', 'palette_offset'))
            if (any(type(value) is not int for value in (width, height, offset, palette))
                    or not 1 <= width <= 1024 or not 1 <= height <= 1024 or offset < 0 or palette < 0
                    or offset+width*height > len(texture) or palette+512 > len(texture)
                    or source['wrap'] not in ('clamp', 'mirror', 'repeat')
                    or source['palette_format'] not in ('rgba5551-be', 'ia16')):
                raise ValueError
            options = dict(format='ci8', width=width, height=height, offset=offset,
                           palette_offset=palette, palette_format=source['palette_format'])
            payload = formats.preview(texture, options)['data_url']
            budget += len(payload)
            if budget > 16*1024*1024:
                raise ValueError
            materials.append(dict(name=f'CI8 {width}×{height}', state='linked', image=payload, wrap=source['wrap']))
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
    except (KeyError, IndexError, TypeError, ValueError, struct.error):
        raise formats.AssetError('The captured model is invalid or changed. Scan ROM Explorer again.') from None
    edges = {tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)}
    note = 'Captured view-space geometry with verified CI8 texture bindings; lighting and animation are not reconstructed.'
    if asset.get('truncated') is True:
        note += ' The capture limit was reached; additional views may be omitted.'
    if mesh.get('source_count', 1) > 1 or any(source.get('source_count', 1) > 1 for source in sources):
        note += ' Some captured bytes match multiple resources or positions; their precise source is unknown.'
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=sorted(edges),
                points=sorted({i for face in faces for i in face}), surfaces=surfaces, materials=materials,
                details=dict(format=asset['label'], vertices=len(vertices), triangles=len(faces)), note=note,
                settings=dict(asset['preview_settings'], mesh=index))
