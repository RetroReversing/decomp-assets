"""Local scene geometry in variable-chunk RNC resources observed in RAM."""
import hashlib
import struct
from collections import defaultdict

from .. import formats, rnc
from . import (
    chunked_scene_models,
    runtime_f3dlx_packed_frames,
    runtime_packed_frame_groups,
    runtime_variable_rnc_textures,
)

LAYOUT = 'runtime-chunked-scene-models'
_MAX_TOTAL = 128 * 1024 * 1024
_MAX_MEMBER = 2 * 1024 * 1024
_MAX_POSES = 4


def _poses(captures, models):
    """Link a captured pose only when its entire ordered topology is unique."""
    by_topology = defaultdict(list)
    for model in models:
        key = len(model['vertices']), tuple(map(tuple, model['faces']))
        by_topology[key].append(model['index'])
    poses = defaultdict(list)
    seen = set()
    for asset in captures:
        for mesh in asset['meshes']:
            key = mesh['vertices'], tuple(map(tuple, mesh['faces']))
            candidates = by_topology.get(key, [])
            if len(candidates) != 1:
                continue
            index = candidates[0]
            identity = index, mesh['data']
            if identity in seen or len(poses[index]) >= _MAX_POSES:
                continue
            seen.add(identity)
            poses[index].append(dict(offset=asset['offset'], meshes=[mesh],
                                     label=asset['label'], preview_settings=asset['preview_settings']))
    return poses


def _captured(raw, models, snapshots, check):
    """Require distinct, nontrivial runs of complete source vertices in RAM."""
    confirmed = set()
    for model in models:
        check()
        parts = chunked_scene_models._directory(raw, model['start'], model['end'])
        if not parts:
            continue
        lo, hi = parts[4]
        size = hi-lo-8
        if size < 256:
            continue
        for offset in (0, (size//32)*16, size-256):
            offset = min(offset, size-256)
            sample = raw[lo+8+offset:lo+8+offset+256]
            if len(set(sample)) >= 16 and any(sample in ram for ram in snapshots):
                confirmed.add(hashlib.sha256(sample).digest())
                break
        if len(confirmed) >= 3:
            return True
    return False


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None, captures=None):
    if not snapshots:
        return []
    result, expanded, pos = [], 0, 0
    while (pos := image.find(b'RNC\x81', pos)) >= 0:
        check()
        start = pos
        pos += 4
        block = runtime_variable_rnc_textures.layout(image, start)
        if not block:
            continue
        expanded += block['size']
        if expanded > _MAX_TOTAL:
            break
        try:
            raw = rnc.unpack_chunked(image, block, check=check)
        except rnc.RncError:
            continue
        models = chunked_scene_models.models(raw, check=check)
        if not models or not _captured(raw, models, snapshots, check):
            continue
        if captures is None:
            captures = runtime_f3dlx_packed_frames.regions(image, snapshots, check=check)
        poses = _poses(captures, models)
        groups = runtime_packed_frame_groups.discover(image, snapshots, poses, check)
        grouped = defaultdict(list)
        for model in models:
            lo, hi = model['start'], model['end']
            if hi-lo > _MAX_MEMBER:
                continue
            index = lo // block['chunk_bytes']
            item = dict(name=f"Model {model['index']+1}", index=model['index'],
                member_offset=lo, member_size=hi-lo, digest=hashlib.sha256(raw[lo:hi]).hexdigest(),
                vertices=len(model['vertices']), triangles=len(model['faces']), partial=model['partial'])
            grouped[index].append(item)
            for number, pose in enumerate(poses[model['index']], 1):
                grouped[index].append(dict(item, name=f"Model {model['index']+1} — captured pose {number}", pose=pose))
            if group := groups.get(model['index']):
                group_block = rnc.chunked(image, group['stream'], chunk_bytes=8192)
                group_raw = rnc.unpack_chunked(image, group_block, check=check)
                rows, _, _, _ = runtime_packed_frame_groups.table(group_raw, group['table'])
                for number, (_, count, _, _) in enumerate(rows):
                    if count > 1:
                        grouped[index].append(dict(item, name=f"Model {model['index']+1} — frame group {number+1}",
                                                   frame_group=group, group_index=number))
        end = block['end']
        digest = hashlib.sha256(image[start:end]).hexdigest()
        for index, meshes in sorted(grouped.items()):
            chunk, packed = block['chunks'][index]
            result.append(dict(offset=chunk, size=packed+(packed & 1), stream=start, stream_size=end-start,
                kind='3d model', media='model', layout=LAYOUT, label='RNC scene models', confidence='validated',
                digest=digest, meshes=meshes, vertices=sum(m['vertices'] for m in meshes),
                triangles=sum(m['triangles'] for m in meshes),
                preview_settings=dict(source='rom', format='auto', offset=chunk),
                reason=('Complete source vertex runs from multiple members match captured RAM; '
                        'local meshes are decoded from bounded directories and vertex relocations.')))
    return result


def preview(image, asset, selection):
    try:
        start, size = asset['stream'], asset['stream_size']
        if (type(start) is not int or type(size) is not int or start < 0 or not 0 < size <= len(image)-start
                or hashlib.sha256(image[start:start+size]).hexdigest() != asset['digest']):
            raise ValueError
        block = runtime_variable_rnc_textures.layout(image, start)
        if not block or block['end'] != start+size:
            raise ValueError
        slot = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        item = asset['meshes'][slot]
        offset, length, index = item['member_offset'], item['member_size'], item['index']
        if (any(type(x) is not int for x in (offset, length, index)) or offset < 0
                or not 0 < length <= _MAX_MEMBER or offset+length > block['size']):
            raise ValueError
        chunk, packed = block['chunks'][offset // block['chunk_bytes']]
        if asset['offset'] != chunk or asset['size'] != packed+(packed & 1):
            raise ValueError
        member = rnc.unpack_chunked(image, block, offset, offset+length)
        if hashlib.sha256(member).hexdigest() != item['digest']:
            raise ValueError
        model = chunked_scene_models._member(member, 0, len(member), index, lambda: None)
        if (not model or len(model['vertices']) != item['vertices'] or len(model['faces']) != item['triangles']
                or model['partial'] != item['partial']):
            raise ValueError
    except (IndexError, KeyError, TypeError, ValueError, rnc.RncError):
        raise formats.AssetError('The compressed scene model changed. Scan ROM Explorer again.') from None
    from . import chunked_scene_materials

    linked = chunked_scene_materials.preview(image, block, member, model)
    vertices = linked['vertices'] if linked else model['vertices']
    surfaces = linked['surfaces'] if linked else [
        dict(indices=face, uv=[[0,0]]*3, colors=[[255,255,255,255]]*3, material=None) for face in model['faces']]
    faces = [surface['indices'] for surface in surfaces]
    animation = None
    if 'pose' in item or 'frame_group' in item:
        try:
            group = item.get('frame_group')
            pose = group['pose'] if group else item['pose']
            captured = runtime_f3dlx_packed_frames.preview(image, pose, {'mesh': 0})
            if (len(captured['vertices']) != len(vertices)
                    or [tuple(s['indices']) for s in captured['surfaces']] != list(map(tuple, faces))):
                raise ValueError
            vertices = captured['vertices']
            if group:
                origin, length = group['stream'], group['stream_size']
                if (type(origin) is not int or type(length) is not int or origin < 0
                        or not 0 < length <= len(image)-origin
                        or hashlib.sha256(image[origin:origin+length]).hexdigest() != group['digest']):
                    raise ValueError
                group_block = rnc.chunked(image, origin, chunk_bytes=8192)
                if not group_block or group_block['end'] != origin+length:
                    raise ValueError
                group_raw = rnc.unpack_chunked(image, group_block)
                parsed = runtime_packed_frame_groups.table(group_raw, group['table'])
                if not parsed:
                    raise ValueError
                rows, _, total, table_end = parsed
                if total != group['count'] or table_end != group['table_end']:
                    raise ValueError
                selected = formats.integer(item['group_index'], 'Frame group', 0, len(rows)-1)
                first, count, _, _ = rows[selected]
                mesh = pose['meshes'][0]
                header = mesh['source_header']
                unique = int.from_bytes(image[header+4:header+6], 'big')
                stride = unique*6
                start = header-total*stride
                if (not 16 <= unique <= 256 or start < 0 or count < 2
                        or header+6+2*len(vertices) > len(image)
                        or hashlib.sha256(image[start:header+6+2*len(vertices)]).hexdigest() != group['frames_digest']):
                    raise ValueError
                indices = struct.unpack_from(f'>{len(vertices)}H', image, header+6)
                if max(indices) >= unique:
                    raise ValueError
                sequences = [[[image[start+(first+f)*stride+i*6+k*2]-128 for k in range(3)]
                              for i in indices] for f in range(count)]
                vertices = sequences[0]
                animation = dict(frames=count, vertex_frames=sequences)
        except (IndexError, KeyError, TypeError, ValueError, struct.error, rnc.RncError, formats.AssetError):
            raise formats.AssetError('The captured model changed. Scan ROM Explorer again.') from None
    edges = {tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)}
    note = ('Textures, UVs and supported primitive colors follow the scene commands; '
            'lighting, combiner effects, scene placement and animation are not reconstructed.'
            if linked else 'Local geometry; scene placement, materials and animation are not reconstructed.')
    if animation:
        note = ('These indexed source frames follow a runtime-verified frame lookup table; '
                'the preview rate is adjustable. Available UVs and materials come from the static scene. '
                'Interpolation, lighting and scene placement are not reconstructed.')
    if linked and linked['partial']:
        note += ' Some materials could not be reproduced.'
    if 'pose' in item:
        note += (' This pose was captured at runtime and verified against packed ROM frames; '
                 'its UVs and materials come from the static scene model.')
    if model['partial']:
        note += ' Some display lists could not be decoded and are omitted.'
    result = dict(media='model', vertices=vertices, triangles=len(faces), edges=sorted(edges),
        points=sorted({i for face in faces for i in face}),
        surfaces=surfaces, materials=linked['materials'] if linked else [],
        details=dict(format=asset['label'], vertices=len(vertices), triangles=len(faces)),
        note=note, settings=dict(asset['preview_settings'], mesh=slot))
    if animation:
        result['animation'] = animation
    return result
