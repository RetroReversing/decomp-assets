"""Local model meshes in size-prefixed compressed segmented resources.

The node layout and the custom four-triangle command are documented in the
public engine definitions: https://github.com/n64decomp/perfect_dark/blob/master/src/include/gbiex.h
"""
import struct
import zlib

from .. import formats

LAYOUT = 'rare-segment-model'
MAX_EXPANDED = 2 * 1024 * 1024
MAX_TOTAL = 256 * 1024 * 1024


def _inflate(image, offset, end):
    if offset < 0 or offset+5 > end or end > len(image) or image[offset:offset+2] != b'\x11\x73':
        return None
    size = int.from_bytes(image[offset+2:offset+5], 'big')
    if not 28 <= size <= MAX_EXPANDED:
        return None
    decoder = zlib.decompressobj(-15)
    try:
        data = decoder.decompress(image[offset+5:end], size+1)
    except zlib.error:
        return None
    if not decoder.eof or len(data) != size:
        return None
    return data, end - len(decoder.unused_data)


def _pointer(word, size):
    offset = word & 0xffffff
    return offset if word >> 24 == 5 and offset < size else None


def _display(data, start, base, count):
    if start % 8 or base + count * 12 > len(data) or not 0 < count <= 4096:
        return None
    vertices, faces, cache = [], [], {}
    for pos in range(start, min(len(data)-7, start+65536), 8):
        word, arg = struct.unpack_from('>II', data, pos)
        op = word >> 24
        if op == 0xb8:
            return (vertices, faces) if arg == 0 and vertices and faces else None
        if op in (0x06, 0xb0):
            # Calls and conditional branches can change which commands execute.
            return None
        if op == 4:
            length = word & 0xffff
            n, slot = length // 12, (word >> 16) & 15
            rel = arg & 0xffffff
            if (arg >> 24 != 4 or length % 12 or not n or n > 16 or slot+n > 16
                    or rel % 12 or rel+length > count*12):
                return None
            for j in range(n):
                xyz = struct.unpack_from('>hhh', data, base+rel+j*12)
                cache[slot+j] = len(vertices)
                vertices.append(list(xyz))
        elif op in (0xb1, 0xbf):
            if op == 0xb1:
                candidates = [((arg >> (j*8)) & 15, (arg >> (j*8+4)) & 15,
                               (word >> (j*4)) & 15) for j in range(4)]
            else:
                raw = [(arg >> shift) & 255 for shift in (16, 8, 0)]
                if any(value % 10 for value in raw):
                    return None
                candidates = [tuple(value//10 for value in raw)]
            for face in candidates:
                if not any(face):
                    continue
                if any(index not in cache for index in face):
                    return None
                faces.append([cache[index] for index in face])
    return None


def meshes(data):
    if len(data) < 28:
        return []
    root = _pointer(struct.unpack_from('>I', data)[0], len(data))
    if root is None or root % 4:
        return []
    pending, seen, parts = [root], set(), []
    while pending and len(seen) < 1024:
        at = pending.pop()
        if at in seen:
            continue
        if at % 4 or at+24 > len(data):
            return []
        seen.add(at)
        kind = struct.unpack_from('>H', data, at)[0] & 255
        ro = _pointer(struct.unpack_from('>I', data, at+4)[0], len(data))
        if ro is None:
            return []
        for off in (8, 12, 16, 20):
            raw = struct.unpack_from('>I', data, at+off)[0]
            if raw:
                child = _pointer(raw, len(data))
                if child is None:
                    return []
                pending.append(child)
        if kind != 24 or ro+24 > len(data):
            continue
        vertex = _pointer(struct.unpack_from('>I', data, ro+12)[0], len(data))
        count = struct.unpack_from('>H', data, ro+16)[0]
        if vertex is None or not count:
            continue
        for off in (0, 4):
            dl = _pointer(struct.unpack_from('>I', data, ro+off)[0], len(data))
            if dl is not None:
                part = _display(data, dl, vertex, count)
                if part:
                    parts.append(part)
    return parts if not pending and len(seen) >= 2 else []


def regions(image, *, check=lambda: None, progress=lambda _: None, **kwargs):
    result, cursor, expanded = [], 0, 0
    while True:
        at = image.find(b'\x11\x73', cursor)
        if at < 0:
            break
        cursor = at + 2
        check()
        if at+5 >= len(image):
            break
        size = int.from_bytes(image[at+2:at+5], 'big')
        if not 64 <= size <= MAX_EXPANDED:
            continue
        # Reject almost all unrelated streams before allocating a full resource.
        decoder = zlib.decompressobj(-15)
        try:
            head = decoder.decompress(image[at+5:min(len(image), at+4096)], 28)
        except zlib.error:
            continue
        if len(head) < 28 or _pointer(struct.unpack_from('>I', head)[0], size) is None:
            continue
        found = _inflate(image, at, min(len(image), at+MAX_EXPANDED+5))
        if not found:
            continue
        data, end = found
        expanded += len(data)
        if expanded > MAX_TOTAL:
            break
        parts = meshes(data)
        if not parts:
            continue
        result.append(dict(offset=at, size=end-at, kind='3d model', media='model', layout=LAYOUT,
            confidence='validated', label=f'Compressed model · {len(parts)} local meshes',
            vertices=sum(len(v) for v, _ in parts), triangles=sum(len(f) for _, f in parts),
            meshes=[dict(name=f'Mesh {i+1}', vertices=len(v), triangles=len(f))
                    for i, (v, f) in enumerate(parts)],
            reason='Segmented model nodes and display lists resolve their bounded local vertices and triangles.',
            preview_settings=dict(source='rom', format='auto', offset=at)))
        cursor = end
    return result


def preview(image, asset, selection):
    found = _inflate(image, asset['offset'], asset['offset']+asset['size'])
    parts = meshes(found[0]) if found and found[1] == asset['offset']+asset['size'] else []
    if not parts:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(parts)-1)
    vertices, faces = parts[index]
    edges = sorted({tuple(sorted((f[i], f[(i+1)%3]))) for f in faces for i in range(3)})
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=edges,
        points=sorted({i for f in faces for i in f}), materials=[],
        surfaces=[dict(indices=f, uv=[[0, 0]]*3, colors=[[255, 255, 255, 255]]*3, material=0) for f in faces],
        details=dict(format='Compressed segmented local mesh', vertices=len(vertices), triangles=len(faces)),
        note='Local geometry only; transforms, materials and animation are not reconstructed.',
        settings=dict(asset['preview_settings'], mesh=index))
