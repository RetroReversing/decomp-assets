"""Runtime-resident indexed float meshes, independently matched to the cartridge."""
import hashlib
import math
import struct

from .. import formats
from .runtime_zip_models import _nonplanar

LAYOUT = 'runtime-float-indexed-models'
_WORD = struct.Struct('>I')
_POINT = struct.Struct('>3f')
_INDICES = struct.Struct('>4H')
_MAX_GROUP = 1024*1024


def _mesh(image, header, delta, lower, upper):
    """Validate and decode a descriptor, its float triples and indexed polygons."""
    if header % 4 or not lower <= header <= upper-48:
        return None
    vertices, polygons = _WORD.unpack_from(image, header+28)[0]+1, _WORD.unpack_from(image, header+40)[0]+1
    vptr, pptr = _WORD.unpack_from(image, header+32)[0], _WORD.unpack_from(image, header+44)[0]
    if (not 4 <= vertices <= 512 or not 1 <= polygons <= 2048
            or vptr >> 24 != 0x80 or pptr >> 24 != 0x80):
        return None
    vo, po = (vptr & 0x1fffffff)+delta, (pptr & 0x1fffffff)+delta
    ve, pe = vo+vertices*12, po+polygons*24
    if vo % 4 or po % 4 or not lower <= vo < ve <= upper or not lower <= po < pe <= upper:
        return None
    points = list(_POINT.iter_unpack(image[vo:ve]))
    if any(not math.isfinite(value) or abs(value) > 1e7 for point in points for value in point):
        return None
    faces = []
    for at in range(po, pe, 24):
        if not _WORD.unpack_from(image, at)[0] & 0x100:
            continue  # The draw loop skips disabled polygons.
        raw = _INDICES.unpack_from(image, at+16)
        if any(index % 3 or index//3 >= vertices for index in raw):
            return None
        a, b, c, d = (index//3 for index in raw)
        if b == c:
            triangles = [(a, b, d)]
        else:
            triangles = [(a, b, c), (a, c, d)]
        if any(len(set(face)) != 3 for face in triangles):
            return None
        faces.extend(triangles)
    used = sorted({index for face in faces for index in face})
    if len(faces) < 3 or not _nonplanar([points[index] for index in used]):
        return None
    return points, faces, vo, ve, po, pe


def regions(image, snapshots, *, check=lambda: None):
    """Match each resident descriptor and all of its data to one original mapping.

    The draw code may rewrite the first polygon byte for runtime sorting; all
    other polygon bytes and every float must match the same cartridge mapping.
    These are resident local meshes, not proof of scene placement or animation.
    """
    found = {}
    for ram in snapshots:
        for at in range(0, len(ram)-47, 4):
            if not at % 0x40000:
                check()
            if ram[at+32] != 0x80 or ram[at+44] != 0x80:
                continue
            vertices, polygons = _WORD.unpack_from(ram, at+28)[0]+1, _WORD.unpack_from(ram, at+40)[0]+1
            if not 4 <= vertices <= 512 or not 1 <= polygons <= 2048:
                continue
            vp = _WORD.unpack_from(ram, at+32)[0] & 0x1fffffff
            pp = _WORD.unpack_from(ram, at+44)[0] & 0x1fffffff
            if vp % 4 or pp % 4 or vp+vertices*12 > len(ram) or pp+polygons*24 > len(ram):
                continue
            anchor = bytes(ram[at:at+48])
            offset = image.find(anchor)
            if offset < 0 or image.find(anchor, offset+1) >= 0:
                continue
            delta = offset-at
            decoded = _mesh(image, offset, delta, 0, len(image))
            if decoded is None:
                continue
            points, faces, vo, ve, po, pe = decoded
            if (image[vo:ve] != ram[vp:vp+vertices*12]
                    or any(image[po+i*24+1:po+i*24+24] != ram[pp+i*24+1:pp+i*24+24]
                           for i in range(polygons))):
                continue
            lo, hi = min(offset, vo, po), max(offset+48, ve, pe)
            if hi-lo > _MAX_GROUP:
                continue
            key = (vo, vertices, po, polygons)
            found.setdefault(key, dict(header=offset, delta=delta, lo=lo, hi=hi,
                                       vertices=len(points), triangles=len(faces)))
    # Page large collections without dropping any validated mesh. Bounding a
    # group's span also makes stale-data checks and previews inexpensive.
    groups = []
    for mesh in sorted(found.values(), key=lambda item: (item['lo'], item['hi'], item['header'])):
        if (not groups or mesh['lo'] > groups[-1]['hi']+0x1000
                or max(groups[-1]['hi'], mesh['hi'])-groups[-1]['lo'] > _MAX_GROUP):
            groups.append(dict(lo=mesh['lo'], hi=mesh['hi'], meshes=[]))
        group = groups[-1]
        group['hi'] = max(group['hi'], mesh['hi'])
        group['meshes'].append(mesh)
    result = []
    for group in groups:
        lo, hi = group['lo'], group['hi']
        meshes = [dict(name=f'Mesh {index+1}', header=mesh['header'], delta=mesh['delta'],
                       vertices=mesh['vertices'], triangles=mesh['triangles'])
                  for index, mesh in enumerate(group['meshes'])]
        result.append(dict(offset=lo, size=hi-lo, kind='3d model', media='model', layout=LAYOUT,
            label='Runtime-resident indexed float meshes', confidence='validated', meshes=meshes,
            vertices=sum(mesh['vertices'] for mesh in meshes), triangles=sum(mesh['triangles'] for mesh in meshes),
            digest=hashlib.sha256(image[lo:hi]).hexdigest(),
            preview_settings=dict(source='rom', format='auto', offset=lo),
            reason='Resident descriptors, float vertices and indexed polygons agree with one cartridge mapping.'))
    return result


def preview(image, asset, selection):
    lo, size, meshes = asset['offset'], asset['size'], asset.get('meshes')
    if (type(lo) is not int or type(size) is not int or not 0 < size <= _MAX_GROUP
            or not 0 <= lo <= len(image)-size or not isinstance(meshes, list) or not meshes):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    if hashlib.sha256(image[lo:lo+size]).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(meshes)-1)
    mesh = meshes[index]
    if not isinstance(mesh, dict) or type(mesh.get('header')) is not int or type(mesh.get('delta')) is not int:
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    parsed = _mesh(image, mesh['header'], mesh['delta'], lo, lo+size)
    if parsed is None:
        raise formats.AssetError('The captured model changed. Scan ROM Explorer again.')
    points, faces, _, _, _, _ = parsed
    edges = {tuple(sorted((face[i-1], face[i]))) for face in faces for i in range(3)}
    return dict(media='model', vertices=points, triangles=len(faces), edges=sorted(edges),
        points=sorted({index for face in faces for index in face}),
        surfaces=[dict(indices=face, uv=[[0,0]]*3, colors=[[255]*4]*3, material=0) for face in faces],
        materials=[], details=dict(format=asset['label'], vertices=len(points), triangles=len(faces)),
        note='Local mesh geometry; scene placement, materials and animation are separate.',
        settings=dict(asset['preview_settings'], mesh=index))
