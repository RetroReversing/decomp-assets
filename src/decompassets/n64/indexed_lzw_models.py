"""Object-local quad geometry in bounded indexed LZW resources."""
import hashlib
import struct

from .. import formats
from . import indexed_lzw, runtime_lzw_textures

LAYOUT = 'indexed-lzw-models'
_MAX_OBJECTS = 4096
_MAX_POLYGONS = 100000


def _mesh(raw, offset, count):
    vertices, faces = [], []
    for index in range(count):
        at = offset+index*36
        points = [struct.unpack_from('>hhh', raw, at+i*8) for i in range(4)]
        first = len(vertices)
        vertices.extend(points)
        for face in ((0, 1, 2), (0, 2, 3)):
            if len({points[i] for i in face}) == 3:
                faces.append(tuple(first+i for i in face))
    return vertices, faces


def _objects(raw):
    if len(raw) < 24:
        return []
    magic, count, total = struct.unpack_from('>3I', raw)
    if magic not in (0xaabbccdd, 0xaabbccde) or not 1 <= count <= _MAX_OBJECTS or not 1 <= total <= _MAX_POLYGONS:
        return []
    head_end = 24+72*count
    if head_end > len(raw):
        return []
    headers = []
    extra = 0
    for index in range(count):
        at = 24+72*index
        n, pointer = struct.unpack_from('>II', raw, at)
        additions = struct.unpack_from('>h', raw, at+0x3a)[0]
        if n > _MAX_POLYGONS or additions < 0 or (pointer != 0xffffffff and pointer >= count):
            return []
        extra += additions
        if extra > _MAX_POLYGONS:
            return []
        if pointer == 0xffffffff and n:
            headers.append((index, n))
    if sum(n for _, n in headers) != total:
        return []
    # The loader reserves the fixed headers, followed by each object's
    # auxiliary records, before its consecutive 36-byte quads.
    offset = head_end+extra*(18 if magic == 0xaabbccde else 32)
    if offset+total*36 > len(raw):
        return []
    meshes = []
    for index, n in headers:
        points, faces = _mesh(raw, offset, n)
        if len(points) >= 4 and faces:
            meshes.append(dict(name=f'Object {index+1}', offset=offset, count=n,
                               vertices=len(points), triangles=len(faces)))
        offset += n*36
    return meshes


def regions(image, *, check=lambda: None, **_):
    result, seen, total = [], set(), 0
    for directory in runtime_lzw_textures.directories(image, check):
        for start, end, kind in directory:
            if kind != 1 or (start, end) in seen or end-start > 2*1024*1024:
                continue
            seen.add((start, end))
            check()
            decoded = indexed_lzw.decode(image[start:end])
            if not decoded:
                continue
            raw, _ = decoded
            total += len(raw)
            if total > 64*1024*1024:
                return result
            if not (meshes := _objects(raw)):
                continue
            result.append(dict(offset=start, size=end-start, kind='3d model', media='model', layout=LAYOUT,
                               label='Compressed object geometry', confidence='inferred', meshes=meshes,
                               vertices=sum(item['vertices'] for item in meshes),
                               triangles=sum(item['triangles'] for item in meshes),
                               digest=hashlib.sha256(raw).hexdigest(),
                               preview_settings=dict(source='rom', format='auto', offset=start),
                               reason='A bounded compressed resource has consistent object and quad counts. '
                                      'Local geometry is inferred; placement, materials and animation are separate.'))
    return result


def preview(image, asset, selection):
    slot = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    start, size = asset['offset'], asset['size']
    if not 0 <= start <= len(image)-size:
        raise formats.AssetError('The model resource is outside the image. Scan ROM Explorer again.')
    decoded = indexed_lzw.decode(image[start:start+size])
    if not decoded or hashlib.sha256(decoded[0]).hexdigest() != asset['digest']:
        raise formats.AssetError('The model resource changed. Scan ROM Explorer again.')
    raw, _ = decoded
    items = _objects(raw)
    if slot >= len(items) or items[slot] != asset['meshes'][slot]:
        raise formats.AssetError('The model geometry changed. Scan ROM Explorer again.')
    points, faces = _mesh(raw, items[slot]['offset'], items[slot]['count'])
    edges = {tuple(sorted((face[i], face[(i+1)%3]))) for face in faces for i in range(3)}
    evidence = next((e for e in asset.get('runtime_evidence', []) if e.get('mesh') == slot), None)
    note = 'Inferred local geometry; placement, materials and animation are separate.'
    details = dict(format='Compressed object quads', vertices=len(points), triangles=len(faces))
    if evidence:
        count, total = evidence.get('observed_quads'), evidence.get('source_quads')
        if (isinstance(count, int) and isinstance(total, int) and 8 <= count <= total <= items[slot]['count']
                and count * 5 >= total * 4):
            note = (f'{count} of {total} distinct local quads were observed at one translation in submitted graphics tasks. '
                    'Other geometry, materials and animation remain unverified.')
            details['runtime_observed_quads'] = count
            details['runtime_source_quads'] = total
    return dict(media='model', vertices=points, triangles=len(faces), edges=sorted(edges),
                points=list(range(len(points))),
                surfaces=[dict(indices=face, uv=[[0, 0]]*3, colors=[[255, 255, 255, 255]]*3, material=0)
                          for face in faces], materials=[],
                details=details, note=note,
                settings=dict(source='rom', format='auto', offset=start, mesh=slot))
