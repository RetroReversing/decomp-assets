"""Bounded local geometry from nested scene records and vertex relocations."""
import struct

from . import display_meshes

_MAX_DIRECTORY = 4096
_MAX_DEPTH = 12
_MAX_LISTS = 4096
_MAX_VERTICES = 65536
_MAX_FACES = 65536


def _directory(raw, start, end):
    if start < 0 or end > len(raw) or end-start < 12:
        return None
    count = int.from_bytes(raw[start:start+4], 'big')
    if not 1 <= count <= _MAX_DIRECTORY or start+8+4*count > end:
        return None
    offsets = struct.unpack_from(f'>{count+1}I', raw, start+4)
    first = (4*(count+2)+7) & ~7
    if (offsets[0] != first or offsets[-1] != end-start
            or any(a >= b for a, b in zip(offsets, offsets[1:]))
            or any(raw[start+4*(count+2):start+first])):
        return None
    return [(start+a, start+b) for a,b in zip(offsets, offsets[1:])]


def _mesh(raw, command, relocations, vertices):
    lo, hi = command
    ra, rb = relocations
    if hi-lo < 16 or (hi-lo) % 8 or rb-ra < 8 or raw[lo] != 4:
        return None
    stride, count = struct.unpack_from('>II', raw, ra)
    if (stride != 12 or not 1 <= count <= 128 or not 8+12*count <= rb-ra <= 15+12*count
            or any(raw[ra+8+12*count:rb])):
        return None
    patches = {}
    for j in range(count):
        offset, kind, index = struct.unpack_from('>3I', raw, ra+8+j*12)
        if (kind != 2 or offset % 8 != 4 or offset+4 > hi-lo or offset in patches
                or raw[lo+offset-4] != 4 or any(raw[lo+offset:lo+offset+4])
                or index*16 >= len(vertices)):
            return None
        patches[offset] = index*16
    loads = {at+4 for at in range(0, hi-lo, 8) if raw[lo+at] == 4}
    if loads != patches.keys():
        return None
    commands = bytearray(raw[lo:hi])
    for offset, index in patches.items():
        struct.pack_into('>I', commands, offset, index)
    # Relocated vertex addresses are local to a temporary buffer; original
    # command and vertex bytes remain untouched for a rebuild.
    base = len(commands)
    commands.extend(vertices)
    geometry = display_meshes.geometry(commands, 0, base, {0: base}, vertex_end=len(commands),
        extra_state=lambda word, _: word >> 24 == 0xb2 and (word >> 16) & 255 == 0x14)
    return geometry if geometry and geometry[0] == base else None


def _member(raw, start, end, index, check):
    parts = _directory(raw, start, end)
    if not parts or len(parts) != 5:
        return None
    va, vb = parts[4]
    if vb-va < 8:
        return None
    stride, count = struct.unpack_from('>II', raw, va)
    if stride != 16 or not 3 <= count <= _MAX_VERTICES or va+8+16*count != vb:
        return None
    source = raw[va+8:vb]
    stack, meshes, visits, partial = [(*parts[3], 0)], [], 0, False
    vertex_total = face_total = 0
    while stack:
        check()
        lo, hi, depth = stack.pop()
        visits += 1
        if visits > _MAX_LISTS or depth > _MAX_DEPTH:
            return None
        children = _directory(raw, lo, hi)
        if not children:
            continue
        if len(children) == 2:
            mesh = _mesh(raw, children[0], children[1], source)
            if mesh:
                vertex_total += len(mesh[1])
                face_total += len(mesh[2])
                if vertex_total > _MAX_VERTICES or face_total > _MAX_FACES:
                    return None
                meshes.append(mesh)
                continue
            if raw[children[0][0]:children[0][0]+1] == b'\x04':
                partial = True
                continue
        stack.extend((a, b, depth+1) for a,b in reversed(children))
    if not meshes:
        return None
    vertices, faces = [], []
    for _, points, triangles in meshes:
        if len(vertices)+len(points) > _MAX_VERTICES or len(faces)+len(triangles) > _MAX_FACES:
            return None
        base = len(vertices)
        vertices.extend(points)
        faces.extend(tuple(base+i for i in face) for face in triangles)
    return dict(index=index, start=start, end=end, vertices=vertices, faces=faces, partial=partial) if faces else None


def models(raw, *, check=lambda: None):
    """Read closed local meshes; scene transforms, textures and animation are separate."""
    root = _directory(raw, 0, len(raw))
    if not root or len(root) != 2:
        return []
    members = _directory(raw, *root[0])
    if not members or not _directory(raw, *root[1]):
        return []
    result = []
    for index, (start, end) in enumerate(members):
        check()
        model = _member(raw, start, end, index, check)
        if model:
            result.append(model)
    return result
