"""Captured F3DLX geometry corroborated by two indexed packed ROM frames."""
import hashlib
import statistics
import struct

from .. import formats
from . import display_lists, runtime_task_textures

LAYOUT = 'runtime-f3dlx-packed-frames'
_MAX_VERTICES = 256
_MAX_FACES = 8192
_MAX_CANDIDATES = 64


def observations(snapshots, check=lambda: None):
    result = []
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
            cache, loads, faces = {}, set(), []
            for pos in range(0, len(trace)-7, 8):
                word, pointer = struct.unpack_from('>II', trace, pos)
                op = word >> 24
                if op == 4:
                    count, first, address = display_lists._vertex_count(word), (word >> 17) & 127, pointer & 0xffffff
                    if (pointer >> 24 != 0x80 or not count or first+count > 32
                            or address+16*count > len(ram)):
                        cache.clear()
                        continue
                    loads.add((address, address+16*count))
                    cache.update({first+i:address+16*i for i in range(count)})
                elif op == 0xb2 and (word >> 16) & 255 != 0x14:
                    cache.pop((word & 0xffff)//2, None)
                elif op in (0xb0, 0xbe):
                    # Conditional execution cannot be proved from a flattened list.
                    break
                elif op in (0xb1, 0xb5, 0xbf):
                    if op != 0xb5 and pointer >> 24 or op == 0xbf and word & 0xffffff:
                        continue
                    if op == 0xb5:
                        a, b, c, d = ((pointer >> shift) & 255 for shift in (24, 16, 8, 0))
                        triangles = ((a,b,c), (a,c,d))
                    else:
                        triangles = [tuple((v >> shift) & 255 for shift in (16,8,0))
                                     for v in ((word,pointer) if op == 0xb1 else (pointer,))]
                    for triangle in triangles:
                        if all(not i % 2 and i//2 in cache for i in triangle):
                            faces.append(tuple(cache[i//2] for i in triangle))
                            if len(faces) >= _MAX_FACES:
                                break
            runs = []
            for lo, hi in sorted(loads):
                if runs and lo <= runs[-1][1] and max(hi, runs[-1][1])-runs[-1][0] <= 16*_MAX_VERTICES:
                    runs[-1] = (runs[-1][0], max(hi, runs[-1][1]))
                else:
                    runs.append((lo, hi))
            for lo, hi in runs:
                if (hi-lo) % 16 or not 16 <= (hi-lo)//16 <= _MAX_VERTICES:
                    continue
                selected = [tuple((v-lo)//16 for v in face) for face in faces
                            if all(lo <= v < hi and not (v-lo)%16 for v in face)]
                selected = list(dict.fromkeys(face for face in selected if len(set(face)) == 3))
                if len(selected) < 16:
                    continue
                vertices = bytes(ram[lo:hi])
                if len({vertices[i:i+6] for i in range(0,len(vertices),16)}) < 16:
                    continue
                result.append((vertices, selected))
                if len(result) >= _MAX_CANDIDATES:
                    return result
    return result


def _fit(image, header, count, vertices, check, frames=None):
    if header < 0 or header+6+2*count > len(image) or int.from_bytes(image[header:header+4], 'big') != count:
        return None
    unique = int.from_bytes(image[header+4:header+6], 'big')
    if not 16 <= unique <= _MAX_VERTICES:
        return None
    indices = struct.unpack_from(f'>{count}H', image, header+6)
    if max(indices) >= unique or len(set(indices)) < 16:
        return None
    points = [struct.unpack_from('>hhh', vertices, i*16) for i in range(count)]
    stride = unique*6
    frames = ([header-k*stride for k in range(1,65) if header-k*stride >= 0] if frames is None else frames)
    if any(type(at) is not int or at < 0 or at+stride > header for at in frames):
        return None
    for i, left in enumerate(frames):
        check()
        for right in frames[i+1:]:
            best = None
            for j in range(min(count,12)):
                for axis in (0,2):
                    off = indices[j]*6+axis*2
                    x, y = image[left+off]-128, image[right+off]-128
                    d = y-x
                    if abs(d) >= 8 and (best is None or abs(d) > abs(best[0])):
                        best = d, points[j][axis]-x
            if not best:
                continue
            weight = best[1]*256/best[0]
            if not -12 <= weight <= 268:
                continue
            residual = []
            for j, index in enumerate(indices):
                d = [points[j][k] - ((image[left+index*6+k*2]*(256-weight)
                                      + image[right+index*6+k*2]*weight)/256-128) for k in range(3)]
                if abs(d[0]) > 2 or abs(d[2]) > 2:
                    break
                residual.append(d[1])
            else:
                shift = statistics.median(residual)
                if max(abs(value-shift) for value in residual) <= 2:
                    return left, right
    return None


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    result, seen = [], set()
    for data, faces in observations(snapshots, check):
        count = len(data)//16
        pos = attempts = 0
        while (header := image.find(struct.pack('>I', count), pos)) >= 0:
            check()
            pos = header+1
            if header+6+count*2 > len(image):
                continue
            n = int.from_bytes(image[header+4:header+6], 'big')
            if not 16 <= n <= _MAX_VERTICES:
                continue
            indices = struct.unpack_from(f'>{count}H', image, header+6)
            if max(indices) >= n or len(set(indices)) < 16:
                continue
            attempts += 1
            if attempts > _MAX_CANDIDATES:
                break
            match = _fit(image, header, count, data, check)
            if not match:
                continue
            lo = min(match)
            end = header+6+count*2
            key = (header, data, tuple(faces))
            if key in seen:
                break
            seen.add(key)
            digest = hashlib.sha256(image[lo:end]).hexdigest()
            mesh = dict(name='Captured mesh', data=data.hex(), faces=faces, frames=list(match),
                        source_header=header, source_size=end-lo, source_digest=digest,
                        vertices=count, triangles=len(faces))
            result.append(dict(offset=lo, size=end-lo, kind='3d model', media='model', layout=LAYOUT,
                               label='Captured packed-frame model', confidence='validated', header=header,
                               digest=digest, meshes=[mesh],
                               vertices=count, triangles=len(faces),
                               preview_settings=dict(source='rom', format='auto', offset=lo),
                               reason='Every captured vertex fits two indexed packed ROM frames with a common interpolation.'))
            break
    merged = {}
    for asset in result:
        key = asset['offset'], asset['header'], asset['digest']
        if key not in merged:
            merged[key] = asset
        else:
            parent = merged[key]
            mesh = asset['meshes'][0]
            mesh['name'] = f"Captured mesh {len(parent['meshes'])+1}"
            parent['meshes'].append(mesh)
            parent['vertices'] += mesh['vertices']
            parent['triangles'] += mesh['triangles']
    return list(merged.values())


def preview(image, asset, selection):
    try:
        start = asset['offset']
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        size, header = mesh['source_size'], mesh['source_header']
        if not 0 <= start < start+size <= len(image) or hashlib.sha256(image[start:start+size]).hexdigest() != mesh['source_digest']:
            raise ValueError
        raw = bytes.fromhex(mesh['data'])
        if len(raw) % 16 or not 16 <= len(raw)//16 <= _MAX_VERTICES:
            raise ValueError
        count = len(raw)//16
        frames = mesh['frames']
        if not isinstance(frames, list) or len(frames) != 2 or min(frames) < start:
            raise ValueError
        if not _fit(image, header, count, raw, lambda: None, frames=frames):
            raise ValueError
        vertices = [struct.unpack_from('>hhh', raw, i*16) for i in range(count)]
        faces = mesh['faces']
        if (not 16 <= len(faces) <= _MAX_FACES or len(set(vertices)) < 16
                or any(len(f) != 3 or any(type(i) is not int or not 0 <= i < count for i in f) for f in faces)):
            raise ValueError
    except (KeyError, TypeError, ValueError, struct.error):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.') from None
    edges = {tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)}
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=sorted(edges),
                points=sorted({i for face in faces for i in face}),
                surfaces=[dict(indices=face, uv=[[0,0]]*3, colors=[[255,255,255,255]]*3, material=None) for face in faces],
                materials=[], details=dict(format=asset['label'], vertices=count, triangles=len(faces)),
                note='Captured local geometry; materials, scene placement and animation are not reconstructed.',
                settings=dict(asset['preview_settings'], mesh=index))
