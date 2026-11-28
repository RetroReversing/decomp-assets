"""Structurally checked local meshes in indexed compressed resources."""
import hashlib

from .. import formats
from . import display_meshes, indexed_bitstream_images, runtime_zip_models

LAYOUT = 'indexed-bitstream-model'
_MAX_VERTICES = 65536
_MAX_COMMANDS = 131072


def _state(word, argument):
    # F3DEX2 modify-vertex colour and texture coordinates do not move points.
    return word >> 16 in (0x0210, 0x0214)


def _combined(data):
    if len(data) < 8:
        return None
    vertices = int.from_bytes(data[:4], 'big')
    count_at = 4+vertices*16
    if not 4 <= vertices <= _MAX_VERTICES or count_at+4 > len(data):
        return None
    count = int.from_bytes(data[count_at:count_at+4], 'big')
    if not 1 <= count <= _MAX_COMMANDS or count_at+4+count*8 > len(data):
        return None
    vertex_end = 8+vertices*16
    return bytes(8)+data[4:count_at]+data[count_at+4:count_at+4+count*8], vertex_end


def _meshes(data, check):
    parsed = _combined(data)
    if parsed is None:
        return []
    combined, begin = parsed
    result, accepted = [], begin
    for at in range(begin, len(combined)-7, 8):
        if not (at-begin) % 8192:
            check()
        if at < accepted or combined[at] != 1:
            continue
        mesh = display_meshes.geometry(combined, at, len(combined), {4: 8}, vertex_end=begin, extra_state=_state)
        if not mesh:
            continue
        end, points, faces = mesh
        used = sorted({i for face in faces for i in face})
        if len(faces) < 3 or not runtime_zip_models._nonplanar([points[i] for i in used]):
            continue
        result.append(dict(name=f'Mesh {len(result)+1}', offset=at-begin, size=end-at,
                           vertices=len(points), triangles=len(faces)))
        accepted = end
        if len(result) >= 128:
            break
    return result


def regions(image, *, check=lambda: None, **_):
    result, total = [], 0
    for base, files in indexed_bitstream_images.directories(image, check):
        for i, (name, kind, offset, size) in enumerate(files[:-1]):
            if kind != 2 or not name.lower().endswith('.bdl'):
                continue
            check()
            end = files[i+1][2]
            if end <= offset or end-offset > 8*1024*1024:
                continue
            total += size
            if total > 128*1024*1024:
                return result
            start, packed = base+offset, end-offset
            data = indexed_bitstream_images.unpack(image[start:start+packed], size)
            if data is None or not (meshes := _meshes(data, check)):
                continue
            result.append(dict(offset=start, size=packed, expanded_size=size, kind='3d model', media='model',
                               layout=LAYOUT, label=name, confidence='inferred', meshes=meshes,
                               vertices=sum(m['vertices'] for m in meshes), triangles=sum(m['triangles'] for m in meshes),
                               digest=hashlib.sha256(image[start:start+packed]).hexdigest(),
                               preview_settings=dict(source='rom', format='auto', offset=start),
                               reason='An indexed resource contains bounded vertices and closed display lists. '
                                      'Up to 128 meshes are shown per resource; runtime use, scene placement, materials and animation are separate.'))
    return result


def preview(image, asset, selection):
    start, size = asset['offset'], asset['size']
    if not 0 <= start <= len(image)-size or hashlib.sha256(image[start:start+size]).hexdigest() != asset['digest']:
        raise formats.AssetError('The model resource changed. Scan ROM Explorer again.')
    data = indexed_bitstream_images.unpack(image[start:start+size], asset['expanded_size'])
    parsed = _combined(data) if data is not None else None
    if parsed is None:
        raise formats.AssetError('The model resource changed. Scan ROM Explorer again.')
    combined, begin = parsed
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    item = asset['meshes'][index]
    offset = begin+item['offset']
    result = display_meshes.preview(combined, dict(offset=offset, size=item['size'], label=asset['label'],
                                    address_maps=[(4, 8)], preview_settings=asset['preview_settings']), {},
                                    extra_state=_state)
    result['note'] = 'Inferred local geometry; runtime use, scene placement, materials and animation are separate.'
    return result
