"""Local FORM geometry in packed main filesystem files.

VTX1, FAC1, MAT1 and COL1 layouts follow the public-domain PartyPlanner64 FORM
reader; basic object transforms, colors and textures can be reconstructed.
"""
import math
import struct

from .. import formats
from . import mainfs, mainfs_embedded_motion

LAYOUT = 'mainfs-form-model'


def _animation_overrides(tracks, frame):
    """Sample the reference viewer's linear object tracks at a whole frame."""
    result = {}
    kinds = {'Translation': 0, 'Rotation': 3, 'Scale': 6}
    axes = {'X': 0, 'Y': 1, 'Z': 2}
    for track in tracks:
        component = kinds[track['kind']] + axes[track['axis']]
        target = result.setdefault(track['object_index'], {})
        keys = track['keyframes']
        if component in target or not keys:
            raise formats.AssetError('The animation has duplicate or empty tracks. Choose another animation.')
        if frame <= keys[0][0]:
            value = keys[0][1]
        elif frame >= keys[-1][0]:
            value = keys[-1][1]
        else:
            right = next(i for i in range(1, len(keys)) if keys[i][0] >= frame)
            left = right - 1
            fraction = (frame - keys[left][0]) / (keys[right][0] - keys[left][0])
            value = keys[left][1] + fraction * (keys[right][1] - keys[left][1])
        if not math.isfinite(value) or abs(value) > 1e6:
            raise formats.AssetError('The animation has unsupported values. Choose another animation.')
        target[component] = value
    return result


def _place(data, vertices, surfaces, face_surfaces, skeletons=(), *, partial_info=None, overrides=None):
    """Place a complete, unambiguous object and static skeleton tree."""
    if len(data) < 4:
        return None
    count = int.from_bytes(data[:2], 'big')
    if not 1 <= count <= 4096:
        return None
    nodes, pos, object_index, targeted = {}, 4, 0, set()
    for _ in range(count):
        if pos + 5 > len(data):
            return None
        size, kind, identity = struct.unpack_from('>HBH', data, pos)
        end, body = pos + size + 2, pos + 5
        if size < 3 or end > len(data):
            return None
        children, faces = [], None
        if kind == 0x3d:
            if body + 2 > end:
                return None
            n = int.from_bytes(data[body:body+2], 'big')
            if body + 2 + 2*n + 36 > end:
                return None
            children = list(struct.unpack_from(f'>{n}H', data, body+2)) if n else []
            transform = body + 2 + 2*n
        elif kind == 0x3a:
            if body + 5 + 36 > end:
                return None
            start, length = struct.unpack_from('>HH', data, body+1)
            if start + length > len(face_surfaces):
                return None
            faces, transform = range(start, start+length), body+5
        elif kind == 0x10:
            if body + 2 + 36 > end:
                return None
            children = [int.from_bytes(data[body:body+2], 'big')]
            transform = body + 2
        else:
            # Other nodes may carry skeletons or other data. Unreachable ones
            # do not affect a completely proven basic tree.
            nodes.setdefault(identity, []).append((kind, [], None, None))
            pos = end
            continue
        values = struct.unpack_from('>9f', data, transform)
        if not all(math.isfinite(x) and abs(x) <= 1e6 for x in values):
            return None
        if kind == 0x3d:
            if overrides and object_index in overrides:
                targeted.add(identity)
                values = list(values)
                for component, value in overrides[object_index].items():
                    values[component] = value
                values = tuple(values)
            object_index += 1
        nodes.setdefault(identity, []).append((kind, children, faces, values))
        pos = end
    if (overrides and any(index >= object_index for index in overrides)
            or any(len(nodes[identity]) != 1 for identity in targeted)):
        return None
    if 0 not in nodes or len(nodes[0]) != 1:
        return None
    skls = {}
    for chunk in skeletons:
        if len(chunk) < 3:
            return None
        identity, n = struct.unpack_from('>HB', chunk)
        if identity in skls or not n or 3 + n*56 > len(chunk):
            return None
        entries = []
        for index in range(n):
            at = 3 + index*56
            obj = int.from_bytes(chunk[at+1:at+3], 'big')
            transform = struct.unpack_from('>9f', chunk, at+3)
            sibling = int.from_bytes(chunk[at+0x33:at+0x35], 'big')
            parent = int.from_bytes(chunk[at+0x35:at+0x37], 'big')
            if not all(math.isfinite(x) and abs(x) <= 1e6 for x in transform):
                return None
            entries.append((obj, transform, sibling, parent))
        skls[identity] = entries
    face_owners, meshes, omitted, visits, expanded, reached = {}, [], False, 0, 0, set()
    pending = [(('obj', 0), (), frozenset())]
    while pending:
        key, parents, ancestors = pending.pop()
        visits += 1
        if key in ancestors or len(parents) >= 128 or visits > 65536:
            return None
        ancestors = ancestors | {key}
        if key[0] == 'skl':
            _, identity, index = key
            entries = skls.get(identity)
            if entries is None or index >= len(entries):
                return None
            obj, values, _, parent = entries[index]
            chain = (values,) + parents
            pending.append((('obj', obj), chain, ancestors))
            if parent:
                child = index + 1
                while True:
                    if child >= len(entries) or len(pending) >= 65536:
                        return None
                    pending.append((('skl', identity, child), chain, ancestors))
                    sibling = entries[child][2]
                    if not sibling:
                        break
                    child += sibling
            continue
        if key[0] == 'obj':
            identity = key[1]
            group = nodes.get(identity)
            if group is None or len(pending) + len(group) > 65536:
                return None
            # The format permits several entries with one global ID. A
            # reference names the entire ordered group, not just one entry.
            pending.extend((('entry', identity, i), parents, ancestors) for i in reversed(range(len(group))))
            continue
        identity = key[1]
        if identity not in nodes or key[2] >= len(nodes[identity]):
            return None
        kind, children, faces, values = nodes[identity][key[2]]
        if identity in targeted:
            reached.add(identity)
        if kind in (0x3e, 0x61):
            # The reference viewer skips these non-mesh object types; their
            # purpose remains unknown, so label the result as partial.
            omitted = True
            continue
        if kind not in (0x3d, 0x3a, 0x10):
            return None
        chain = (values,) + parents
        if faces is not None:
            for face in faces:
                if face in face_owners and face_owners[face] != key:
                    return None
                face_owners[face] = key
                lo, hi = face_surfaces[face]
                expanded += hi - lo
                if expanded > 131072:
                    return None
            meshes.append((faces, chain))
        if kind == 0x10:
            pending.append((('skl', children[0], 0), chain, ancestors))
        else:
            if len(pending) + len(children) > 65536:
                return None
            pending.extend((('obj', child), chain, ancestors) for child in children)
    if reached != targeted or set(face_owners) != set(range(len(face_surfaces))):
        return None
    placed_vertices, placed_surfaces = [], []
    for faces, chain in meshes:
        indices = {}
        for face in faces:
            lo, hi = face_surfaces[face]
            for surface in surfaces[lo:hi]:
                mapped = []
                for index in surface['indices']:
                    if index not in indices:
                        x, y, z = vertices[index]
                        for tx, ty, tz, rx, ry, rz, sx, sy, sz in chain:
                            x, y, z = x*sx, y*sy, z*sz
                            a, b, c = map(math.radians, (rx, ry, rz))
                            y, z = y*math.cos(a)-z*math.sin(a), y*math.sin(a)+z*math.cos(a)
                            x, z = x*math.cos(b)+z*math.sin(b), -x*math.sin(b)+z*math.cos(b)
                            x, y = x*math.cos(c)-y*math.sin(c), x*math.sin(c)+y*math.cos(c)
                            x, y, z = x+tx, y+ty, z+tz
                        if not all(math.isfinite(v) and abs(v) <= 1e12 for v in (x, y, z)):
                            return None
                        indices[index] = len(placed_vertices)
                        placed_vertices.append([x, y, z])
                    mapped.append(indices[index])
                placed_surfaces.append({**surface, 'indices': mapped})
    if placed_surfaces and partial_info is not None:
        partial_info.append(omitted)
    return (placed_vertices, placed_surfaces) if placed_surfaces else None


def _colors(chunks):
    """Resolve bounded material color indices; ambiguous metadata stays white."""
    colors, materials = chunks.get(b'COL1'), chunks.get(b'MAT1')
    if not colors or not materials or len(colors) < 2 or len(materials) < 2:
        return None
    ncolors = int.from_bytes(colors[:2], 'big')
    nmaterials = int.from_bytes(materials[:2], 'big')
    if 2 + 4*ncolors > len(colors) or 2 + 12*nmaterials > len(materials):
        return None
    # The reference reader uses RGB; the fourth byte's opacity is not established.
    palette = [list(colors[2+4*i:5+4*i]) + [255] for i in range(ncolors)]
    indices = [int.from_bytes(materials[4+12*i:6+12*i], 'big') for i in range(nmaterials)]
    return [palette[i] if i < len(palette) else None for i in indices]


def geometry(data, *, texture_indices=None, place=False, placement_info=None, overrides=None):
    """Decode a complete vertex/face pair, rejecting unsupported face types."""
    if data[:4] != b'FORM':
        return None
    chunks, ambiguous, skeletons = {}, set(), []
    at = 8
    while at + 8 <= len(data):
        tag = data[at:at+4]
        at += 4
        if tag == b'HBIN':
            if data[at:at+4] != b'MODE':
                return None
            at += 4
        if at + 4 > len(data):
            return None
        length = int.from_bytes(data[at:at+4], 'big')
        at += 4
        if at + length > len(data):
            return None
        if tag == b'SKL1':
            skeletons.append(data[at:at+length])
        if tag in (b'VTX1', b'FAC1', b'COL1', b'MAT1', b'OBJ1'):
            if tag in chunks:
                if tag in (b'VTX1', b'FAC1'):
                    return None
                ambiguous.add(tag)
            else:
                chunks[tag] = data[at:at+length]
        at += length + (length & 1)
    if at != len(data) or b'VTX1' not in chunks or b'FAC1' not in chunks:
        return None
    v, f = chunks[b'VTX1'], chunks[b'FAC1']
    materials = _colors({k: v for k, v in chunks.items() if k not in ambiguous})
    if len(v) < 8 or len(f) < 8:
        return None
    count = int.from_bytes(v[:2], 'big')
    scale = struct.unpack_from('>f', v, 4)[0]
    if not 3 <= count <= 65535 or 8 + 9*count > len(v) or not math.isfinite(scale) or not 0 < scale <= 1e6:
        return None
    vertices = [list(struct.unpack_from('>hhh', v, 8+9*i)) for i in range(count)]
    vertices = [[axis * scale for axis in vertex] for vertex in vertices]
    face_count = int.from_bytes(f[:2], 'big')
    if not 1 <= face_count <= 16384:
        return None
    surfaces, face_surfaces = [], []
    pos = 8
    for _ in range(face_count):
        if pos >= len(f) or f[pos] not in (0x16, 0x35):
            return None
        number = 3 if f[pos] == 0x16 else 4
        pos += 1
        if pos + 12*number + 5 > len(f):
            return None
        entries = [struct.unpack_from('>Hhff', f, pos+12*i) for i in range(number)]
        if any(e[0] >= count or not math.isfinite(e[2]) or not math.isfinite(e[3]) for e in entries):
            return None
        material, attribute, mode = struct.unpack_from('>hhB', f, pos+12*number)
        face_start = len(surfaces)
        for a, b, c in ([(0, 1, 2)] if number == 3 else [(0, 1, 2), (0, 2, 3)]):
            selected = [entries[a], entries[b], entries[c]]
            indices = [material]*3 if mode == 0x36 else [e[1] for e in selected] if mode == 0x37 else []
            colors = ([materials[i] for i in indices] if materials is not None and len(indices) == 3
                      and all(0 <= i < len(materials) and materials[i] is not None for i in indices)
                      else [[255, 255, 255, 255]]*3)
            surfaces.append(dict(indices=[e[0] for e in selected], uv=[[e[2], e[3]] for e in selected],
                                 colors=colors, material=(texture_indices or {}).get(attribute, 0)))
        face_surfaces.append((face_start, len(surfaces)))
        pos += 12*number + 5
    if place and b'OBJ1' not in ambiguous and (obj := chunks.get(b'OBJ1')):
        partial = []
        if placed := _place(obj, vertices, surfaces, face_surfaces, skeletons, partial_info=partial,
                            overrides=overrides):
            if placement_info is not None:
                placement_info.append('partial static hierarchy' if partial[0] else 'static hierarchy')
            return placed
    return vertices, surfaces


def _textures(data):
    """Resolve face attributes to unique in-file bitmaps, retaining each axis's wrap mode."""
    chunks, at = [], 8
    while at + 8 <= len(data):
        tag = data[at:at+4]
        at += 4
        if tag == b'HBIN':
            if data[at:at+4] != b'MODE':
                return [], {}
            at += 4
        if at + 4 > len(data):
            return [], {}
        length = int.from_bytes(data[at:at+4], 'big')
        at += 4
        if at + length > len(data):
            return [], {}
        chunks.append((tag, at, length))
        at += length + (length & 1)
    if at != len(data):
        return [], {}
    attributes = [(offset, size) for tag, offset, size in chunks if tag == b'ATR1']
    if len(attributes) != 1 or attributes[0][1] < 2:
        return [], {}
    palettes = [int.from_bytes(data[offset:offset+2], 'big') for tag, offset, size in chunks
                if tag == b'PAL1' and size >= 2]
    if len(palettes) != len(set(palettes)):
        return [], {}
    bitmaps, duplicate = {}, set()
    for tag, offset, size in chunks:
        if tag != b'BMP1' or size < 2:
            continue
        identity = int.from_bytes(data[offset:offset+2], 'big')
        if identity in bitmaps:
            duplicate.add(identity)
        bitmaps[identity] = (offset, offset+size)
    images = mainfs.form_images(data) or []
    offset, size = attributes[0]
    count = int.from_bytes(data[offset:offset+2], 'big')
    if count > 256:
        return [], {}
    pos, end = offset+2, offset+size
    parsed = []
    for _ in range(count):
        if pos + 12 > end:
            return [], {}
        length = int.from_bytes(data[pos:pos+2], 'big')
        if length < 10 or pos + length + 2 > end:
            return [], {}
        parsed.append((int.from_bytes(data[pos+10:pos+12], 'big'), data[pos+5], data[pos+6]))
        pos += length + 2
    wraps = {0x2c: 'mirror', 0x2d: 'repeat', 0x2e: 'clamp'}
    materials, indices, pixels = [{}], {}, 0
    for index, (identity, sx, sy) in enumerate(parsed):
        if identity in duplicate or identity not in bitmaps or sx not in wraps or sy not in wraps:
            continue
        lo, hi = bitmaps[identity]
        choices = [item for item in images if lo <= item['preview_settings']['offset'] < hi]
        if len(choices) != 1:
            continue
        settings = choices[0]['preview_settings']
        pixels += settings['width'] * settings['height']
        if pixels > 8 * 1024 * 1024:
            break  # one preview must remain bounded even for adversarial files
        try:
            picture = formats.preview(data + bytes(1024), settings)
        except (formats.AssetError, ValueError, struct.error):
            continue
        if picture.get('media') != 'image':
            continue
        indices[index] = len(materials)
        materials.append(dict(image=picture['data_url'], wrap_s=wraps[sx], wrap_t=wraps[sy],
                              wrap=wraps[sx] if sx == sy else 'repeat'))
    return (materials, indices) if indices else ([], {})


def regions(image, *, check=lambda: None, **kwargs):
    root, files = mainfs.find(image, check)
    if not files:
        return []
    result = []
    for i, (directory, index, at) in enumerate(files):
        if not i % 64:
            check()
        try:
            if mainfs.unpack(image, at, mainfs.PEEK)[:4] != b'FORM':
                continue
            data = mainfs.unpack(image, at)
            parsed = geometry(data, place=True)
        except (formats.AssetError, struct.error):
            continue
        if not parsed:
            continue
        vertices, surfaces = parsed
        # The filesystem has no end offset for its final member. Do not
        # label the rest of the cartridge as model data.
        following = files[i+1][2] if i+1 < len(files) else min(len(image), at + 8 + int.from_bytes(image[at:at+4], 'big'))
        if following <= at:
            continue
        motion = mainfs_embedded_motion.parse(data)
        asset = dict(offset=at, size=following-at, root=root, directory=directory, file=index,
                           kind='3d model', media='model', layout=LAYOUT, confidence='validated',
                           manual_animation_family='mainfs-mtnx', animation_group=root,
                           label=f'FORM geometry {directory}/{index}', vertices=len(vertices), triangles=len(surfaces),
                           meshes=[dict(label='Local geometry', vertices=len(vertices), triangles=len(surfaces))],
                           preview_settings=dict(format='auto', source='rom', offset=at),
                           reason='The bounded filesystem file has consistent vertex and face chunks.')
        if motion:
            asset['embedded_animation'] = dict(frames=motion['frames'], tracks=len(motion['tracks']))
        result.append(asset)
    return result


def preview(image, asset, selection):
    formats.integer(selection.get('mesh', 0), 'Model', 0, 0)
    files = mainfs.files(image, asset['root'])
    if not files or (asset['directory'], asset['file'], asset['offset']) not in files:
        raise formats.AssetError('The filesystem changed. Rescan ROM Explorer.')
    data = mainfs.unpack(image, asset['offset'])
    materials, indices = _textures(data)
    placement = []
    parsed = geometry(data, texture_indices=indices, place=True, placement_info=placement)
    if not parsed:
        raise formats.AssetError('The model changed. Rescan ROM Explorer.')
    vertices, surfaces = parsed
    edges = {tuple(sorted((s['indices'][i], s['indices'][(i+1)%3]))) for s in surfaces for i in range(3)}
    result = dict(media='model', vertices=vertices, triangles=len(surfaces), edges=sorted(edges),
                  points=sorted({i for s in surfaces for i in s['indices']}), surfaces=surfaces, materials=materials,
                  details=dict(format='FORM geometry', vertices=len(vertices), triangles=len(surfaces),
                               placement=placement[0] if placement else 'local geometry'),
                  note='Geometry with available colors and textures. Partial hierarchies omit unsupported objects.',
                  settings=dict(asset['preview_settings']))
    selected = selection.get('animation')
    if selected not in (None, ''):
        from . import mainfs_animation

        embedded = selected == 'embedded'
        if embedded:
            animation = mainfs_embedded_motion.parse(data)
        else:
            offset = formats.integer(selected, 'Animation', 0, len(image)-1)
            if not any(at == offset for _, _, at in files):
                raise formats.AssetError('Choose an animation file from this filesystem.')
            animation = mainfs_animation.parse(mainfs.unpack(image, offset))
        if animation is None:
            raise formats.AssetError('Choose a validated animation file from this filesystem.')
        count = animation['frames']
        if (not placement or not 1 <= count <= 600 or len(vertices)*count > 250000
                or len(surfaces)*count > 500000):
            raise formats.AssetError('This model and animation exceed the preview limits or have no complete hierarchy.')
        frames = []
        for frame in range(count):
            sampled = _animation_overrides(animation['tracks'], frame)
            frame_placement = []
            pose = geometry(data, texture_indices=indices, place=True, placement_info=frame_placement, overrides=sampled)
            if not pose or not frame_placement or pose[1] != surfaces or len(pose[0]) != len(vertices):
                raise formats.AssetError('These animation tracks do not match the model hierarchy. Choose another animation.')
            frames.append(pose[0])
        result['animation'] = dict(frames=count, vertex_frames=frames)
        result['settings']['animation'] = 'embedded' if embedded else offset
        if embedded:
            result['note'] += ' Playback uses embedded linear tracks without game-driven overrides.'
        else:
            result['note'] += (' The animation was selected manually; model association is unverified. '
                               'Playback uses linear keyframe interpolation without game-driven overrides.')
    else:
        result['note'] += ' Animation is separate.'
    return result
