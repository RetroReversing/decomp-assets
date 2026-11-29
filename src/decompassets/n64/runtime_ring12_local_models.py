"""Local indexed meshes matched to captured ring-LZ model resources."""
import hashlib
import struct

from .. import formats
from .runtime_ring12_indexed import _decode
from .runtime_zip_models import _nonplanar

LAYOUT = 'runtime-ring12-local-models'
_MAX_GROUP = 1024*1024


def _records(image, observed, count, stride, check, relocated=False):
    """Find complete matching records, allowing the observed relocated pointer."""
    size = count*stride
    matches = []
    attempts = 0
    for alloc in (size, size+8):
        marker = (alloc//8).to_bytes(2, 'big')
        at = image.find(marker)
        while at >= 0:
            check()
            if at % 8 == 0 and at+8 <= len(image) and image[at+4:at+8] == bytes(4):
                packed = int.from_bytes(image[at+2:at+4], 'big')*8
                if 0 < packed <= size*2+16 and at+8+packed <= len(image):
                    attempts += 1
                    if attempts > 1024 or attempts*size > 16*1024*1024:
                        return []
                    raw = _decode(image[at+8:at+8+packed], size, check)
                    if raw is not None and (raw == observed if not relocated else all(
                            raw[i:i+8] == observed[i:i+8] and raw[i+12:i+24] == observed[i+12:i+24]
                            for i in range(0, size, stride))):
                        matches.append((at, packed+8))
            at = image.find(marker, at+1)
    return matches



def _indexed_relocation(image, observed, ram, record, count, check):
    """Check each stored ID against its captured relocated table entry."""
    offset, size = record
    raw = _decode(image[offset+8:offset+size], count*24, check)
    if raw is None:
        return False
    indices = set()
    for i in range(count):
        index = struct.unpack_from('>I', raw, i*24+8)[0]
        pointer = struct.unpack_from('>I', observed, i*24+8)[0]
        if not 0x80000000 <= pointer < 0xc0000000 or pointer % 4:
            return False
        pointer &= 0x1fffffff
        if pointer+28 > len(ram) or struct.unpack_from('>I', ram, pointer+24)[0] != index:
            return False
        indices.add(index)
    return len(indices) >= 2


def _parts(vertices, polygons):
    points = list(struct.iter_unpack('>4h', vertices))
    faces = [struct.unpack_from('>3H', polygons, i+18) for i in range(0, len(polygons), 24)]
    if any(max(face) >= len(points) or len(set(face)) != 3 for face in faces):
        return []
    adjacency = [set() for _ in points]
    for a, b, c in faces:
        adjacency[a].update((b, c)); adjacency[b].update((a, c)); adjacency[c].update((a, b))
    unseen = {i for face in faces for i in face}
    parts = []
    while unseen:
        stack = [min(unseen)]
        part = set()
        while stack:
            i = stack.pop()
            if i in part:
                continue
            part.add(i)
            stack.extend(adjacency[i]-part)
        unseen -= part
        part_faces = [face for face in faces if face[0] in part]
        if len(part_faces) >= 3 and _nonplanar([points[i][:3] for i in sorted(part)]):
            parts.append((sorted(part), part_faces))
    return parts


def regions(image, snapshots, *, check=lambda: None):
    found = {}
    for ram in snapshots:
        for at in range(0, len(ram)-32, 4):
            if at % 0x40000 == 0:
                check()
            if ram[at+4] != 0x80 or ram[at+8] != 0x80 or ram[at+12] != 0x80:
                continue
            vp, _, pp = struct.unpack_from('>III', ram, at+4)
            faces, vertices = struct.unpack_from('>HH', ram, at+16)
            vp &= 0x1fffffff
            pp &= 0x1fffffff
            if (not 10 <= vertices <= 2048 or not 10 <= faces <= 4096 or vp % 8 or pp % 8
                    or vp+vertices*8 > len(ram) or pp+faces*24 > len(ram)):
                continue
            verts, polys = bytes(ram[vp:vp+vertices*8]), bytes(ram[pp:pp+faces*24])
            parts = _parts(verts, polys)
            if not parts:
                continue
            vr = _records(image, verts, vertices, 8, check)
            pr = _records(image, polys, faces, 24, check, relocated=True)
            if len(pr) > 1:
                # Some records share geometry but carry different resource IDs.
                # Use the captured index-to-pointer mapping only when it selects
                # one complete record; otherwise preserve the ambiguity.
                pr = [record for record in pr if _indexed_relocation(image, polys, ram, record, faces, check)]
            if len(vr) != 1 or len(pr) != 1:
                continue
            vo, vs = vr[0]; po, ps = pr[0]
            lo, hi = min(vo, po), max(vo+vs, po+ps)
            if hi-lo > _MAX_GROUP:
                continue
            key = vo, po
            found[key] = dict(offset=vo, size=vs, vertex_offset=vo, vertex_size=vs,
                polygon_offset=po, polygon_size=ps, vertex_count=vertices, polygon_count=faces,
                kind='3d model', media='model', layout=LAYOUT, confidence='validated',
                vertices=sum(len(part) for part, _ in parts),
                triangles=sum(len(tris) for _, tris in parts),
                label='Captured compressed local mesh parts',
                meshes=[dict(name=f'Part {i+1}', vertices=len(part), triangles=len(tris))
                        for i, (part, tris) in enumerate(parts)],
                digest=hashlib.sha256(image[vo:vo+vs]+image[po:po+ps]).hexdigest(),
                preview_settings=dict(source='rom', format='auto', offset=vo),
                reason='Complete compressed vertex and polygon records match one captured model descriptor.')
    return list(found.values())


def preview(image, asset, selection):
    lo, size = asset['offset'], asset['size']
    if (type(lo) is not int or type(size) is not int or not 0 < size <= _MAX_GROUP
            or not 0 <= lo <= len(image)-size or asset.get('vertex_offset') != lo
            or asset.get('vertex_size') != size):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    decoded, packed = [], []
    for field, stride in (('vertex', 8), ('polygon', 24)):
        off, n, count = (asset.get(field+'_offset'), asset.get(field+'_size'), asset.get(field+'_count'))
        limit = 2048 if field == 'vertex' else 4096
        if (type(off) is not int or type(n) is not int or type(count) is not int or not 10 <= count <= limit
                or not 0 <= off < off+n <= len(image) or n < 8 or n-8 > count*stride*2+16
                or image[off+4:off+8] != bytes(4)
                or int.from_bytes(image[off:off+2], 'big')*8 not in (count*stride, count*stride+8)
                or int.from_bytes(image[off+2:off+4], 'big')*8 != n-8):
            raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
        packed.append(image[off:off+n])
        decoded.append(_decode(image[off+8:off+n], count*stride, lambda: None))
    if hashlib.sha256(b''.join(packed)).hexdigest() != asset.get('digest') or any(data is None for data in decoded):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    parts = _parts(*decoded)
    if not parts:
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(parts)-1)
    indices, faces = parts[index]
    vertices = list(struct.iter_unpack('>4h', decoded[0]))
    remap = {old: new for new, old in enumerate(indices)}
    faces = [tuple(remap[i] for i in face) for face in faces]
    edges = {tuple(sorted((face[i-1], face[i]))) for face in faces for i in range(3)}
    return dict(media='model', vertices=[vertices[i][:3] for i in indices], triangles=len(faces),
        edges=sorted(edges), points=list(range(len(indices))),
        surfaces=[dict(indices=face, uv=[[0, 0]]*3, colors=[[255]*4]*3, material=0) for face in faces],
        materials=[], details=dict(format=asset['label'], vertices=len(indices), triangles=len(faces)),
        note='Local mesh part; joint placement, materials and animation are separate.',
        settings=dict(asset['preview_settings'], mesh=index))
