"""Task-reached generated geometry corroborated by compressed position tables."""
import hashlib
import struct

from .. import formats
from . import display_lists, runtime_lsb_lz

LAYOUT = 'runtime-generated-lz-model'
_MAX_OUTPUT = 1024 * 1024
_MAX_TOTAL = 64 * 1024 * 1024
_MAX_CANDIDATES = 8192
_MAX_MESHES = 128
_MAX_FACES = 8192


def _streams(image, check):
    # Both parameter pairs have been observed loading generated geometry;
    # arbitrary bit patterns can decode, so tasks must corroborate positions.
    markers = (b'\x00\x0a\x00\x05', b'\x00\x09\x00\x04')
    pos = count = total = 0
    while count < _MAX_CANDIDATES:
        found = [at for marker in markers if (at := image.find(marker, pos)) >= 0]
        if not found:
            break
        at = min(found)
        pos = at + 4
        if at < 4:
            continue
        count += 1
        if not count % 128:
            check()
        start = at - 4
        size = int.from_bytes(image[start:at], 'big')
        if not 65568 < size <= _MAX_OUTPUT:
            continue
        total += size
        if total > _MAX_TOTAL:
            break
        source = image[start:start + min(len(image) - start, 2 * size + 128)]
        result = runtime_lsb_lz.decode(source, max_output=_MAX_OUTPUT)
        if result:
            raw, used = result
            yield start, used, raw


def has_resources(image, check=lambda: None):
    """Capture frames only when several bounded candidate streams decode."""
    for number, _ in enumerate(_streams(image, check), 1):
        if number >= 4:
            return True
    return False


def _batches(ram, task, check):
    """Follow submitted F3DEX2 lists, retaining faces under each matrix."""
    if len(task) != 64:
        return []
    words = struct.unpack('>16I', task)
    pc = words[12] & 0x1fffffff
    if words[0] != 1:
        return []
    segments, stack, visited = {0: 0}, [], set()
    cache, faces, groups = {}, [], []

    def resolve(pointer):
        space = pointer >> 24
        if space in (0x80, 0xa0):
            return pointer & 0x1fffffff
        # Some tasks retain the cached/uncached address bit on segmented
        # pointers. The RSP still takes the low four bits as the segment.
        if space & 0xf0 in (0x80, 0xa0):
            space &= 15
        return segments.get(space, -0x1000000) + (pointer & 0xffffff)

    def flush():
        nonlocal faces
        if faces:
            groups.append(faces)
            faces = []

    for step in range(65536):
        if not step % 1024:
            check()
        key = pc, tuple(stack)
        if key in visited or pc % 8 or not 0 <= pc <= len(ram) - 8:
            break
        visited.add(key)
        word, pointer = struct.unpack_from('>II', ram, pc)
        op = word >> 24
        if word & 0xffff0000 == 0xdb060000 and not (word & 0xffff) % 4:
            slot = (word & 0xffff) // 4
            if slot < 16 and pointer >> 24 in (0, 0x80, 0xa0):
                segments[slot] = pointer & 0x1fffffff
        elif op == 0xde:
            target = resolve(pointer)
            if target % 8 or not 0 <= target <= len(ram) - 8 or len(stack) >= 32:
                break
            if not word >> 16 & 0xff:
                stack.append(pc + 8)
            pc = target
            continue
        elif op == 0xdf:
            if not stack:
                break
            pc = stack.pop()
            continue
        elif op in (0xda, 0xd8):
            flush()
            cache = {}
        elif op == 1:
            count = display_lists._vertex_count(word)
            first = ((word >> 1) & 127) - count
            address = resolve(pointer)
            if count and 0 <= first < first + count <= 64 and 0 <= address <= len(ram) - 16 * count:
                for i in range(count):
                    cache[first + i] = bytes(ram[address + 16*i:address + 16*(i+1)])
            else:
                cache = {}
        elif op in (5, 6, 7):
            for triangle in ((word,) if op == 5 else (word, pointer)):
                indices = tuple((triangle >> shift) & 255 for shift in (16, 8, 0))
                if all(index % 2 == 0 and index // 2 in cache for index in indices):
                    faces.append(tuple(cache[index // 2] for index in indices))
                    if len(faces) >= _MAX_FACES:
                        flush()
                        return groups
        pc += 8
    flush()
    return groups


def regions(image, frames, *, check=lambda: None):
    """Keep meshes only when all their positions occur in one decoded resource."""
    groups = [group for ram, task in frames for group in _batches(ram, task, check)]
    if not groups:
        return []
    result = []
    for start, used, raw in _streams(image, check):
        meshes, seen = [], set()
        positions = {}
        for group in groups:
            vertices, faces, indices = [], [], {}
            for face in group:
                for vertex in face:
                    point = vertex[:6]
                    if point not in positions:
                        positions[point] = raw.find(point) >= 0
                if any(not positions[vertex[:6]] for vertex in face):
                    continue
                indices_face = []
                for vertex in face:
                    if vertex not in indices:
                        indices[vertex] = len(vertices)
                        vertices.append(vertex)
                    indices_face.append(indices[vertex])
                if len(set(indices_face)) == 3:
                    faces.append(indices_face)
            if len(faces) < 3 or len({v[:6] for v in vertices}) < 4:
                continue
            encoded = b''.join(vertices).hex()
            identity = encoded, tuple(tuple(face) for face in faces)
            if identity in seen:
                continue
            seen.add(identity)
            meshes.append(dict(name=f'Mesh {len(meshes)+1}', data=encoded, faces=faces,
                               vertices=len(vertices), triangles=len(faces)))
            if len(meshes) >= _MAX_MESHES:
                break
        if meshes:
            result.append(dict(offset=start, size=used, kind='3d model', media='model', layout=LAYOUT,
                               label='Runtime-generated geometry', confidence='validated',
                               decoded_size=len(raw), digest=hashlib.sha256(raw).hexdigest(), meshes=meshes,
                               vertices=sum(m['vertices'] for m in meshes),
                               triangles=sum(m['triangles'] for m in meshes),
                               preview_settings=dict(source='rom', format='auto', offset=start),
                               reason='A submitted graphics task supplies triangles; every shown position occurs '
                                      'in this decoded resource. The game assembles the vertices at runtime.'))
    return result


def preview(image, asset, selection):
    result = runtime_lsb_lz.decode(image[asset['offset']:asset['offset']+asset['size']], max_output=_MAX_OUTPUT)
    if not result or hashlib.sha256(result[0]).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    raw = result[0]
    try:
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        data = bytes.fromhex(mesh['data'])
        if len(data) % 16 or len(data) > _MAX_FACES * 3 * 16:
            raise ValueError
        vertices = [struct.unpack_from('>3h', data, at) for at in range(0, len(data), 16)]
        if any(raw.find(data[at:at+6]) < 0 for at in range(0, len(data), 16)):
            raise ValueError
        faces = mesh['faces']
        if len(faces) > _MAX_FACES or any(len(f) != 3 or any(not isinstance(i, int) or not 0 <= i < len(vertices) for i in f) for f in faces):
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
