"""Local FORM geometry in packed main filesystem files.

VTX1, FAC1, MAT1 and COL1 layouts follow the public-domain PartyPlanner64 FORM
reader; object transforms, textures and animation are not reconstructed here.
"""
import math
import struct

from .. import formats
from . import mainfs

LAYOUT = 'mainfs-form-model'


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


def geometry(data):
    """Decode a complete vertex/face pair, rejecting unsupported face types."""
    if data[:4] != b'FORM':
        return None
    chunks, ambiguous = {}, set()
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
        if tag in (b'VTX1', b'FAC1', b'COL1', b'MAT1'):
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
    surfaces = []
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
        material, _, mode = struct.unpack_from('>hhB', f, pos+12*number)
        for a, b, c in ([(0, 1, 2)] if number == 3 else [(0, 1, 2), (0, 2, 3)]):
            selected = [entries[a], entries[b], entries[c]]
            indices = [material]*3 if mode == 0x36 else [e[1] for e in selected] if mode == 0x37 else []
            colors = ([materials[i] for i in indices] if materials is not None and len(indices) == 3
                      and all(0 <= i < len(materials) and materials[i] is not None for i in indices)
                      else [[255, 255, 255, 255]]*3)
            surfaces.append(dict(indices=[e[0] for e in selected], uv=[[e[2], e[3]] for e in selected],
                                 colors=colors, material=0))
        pos += 12*number + 5
    return vertices, surfaces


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
            parsed = geometry(mainfs.unpack(image, at))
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
        result.append(dict(offset=at, size=following-at, root=root, directory=directory, file=index,
                           kind='3d model', media='model', layout=LAYOUT, confidence='validated',
                           label=f'FORM geometry {directory}/{index}', vertices=len(vertices), triangles=len(surfaces),
                           meshes=[dict(label='Local geometry', vertices=len(vertices), triangles=len(surfaces))],
                           preview_settings=dict(format='auto', source='rom', offset=at),
                           reason='The bounded filesystem file has consistent vertex and face chunks.'))
    return result


def preview(image, asset, selection):
    formats.integer(selection.get('mesh', 0), 'Model', 0, 0)
    files = mainfs.files(image, asset['root'])
    if not files or (asset['directory'], asset['file'], asset['offset']) not in files:
        raise formats.AssetError('The filesystem changed. Rescan ROM Explorer.')
    parsed = geometry(mainfs.unpack(image, asset['offset']))
    if not parsed:
        raise formats.AssetError('The model changed. Rescan ROM Explorer.')
    vertices, surfaces = parsed
    edges = {tuple(sorted((s['indices'][i], s['indices'][(i+1)%3]))) for s in surfaces for i in range(3)}
    return dict(media='model', vertices=vertices, triangles=len(surfaces), edges=sorted(edges),
                points=sorted({i for s in surfaces for i in s['indices']}), surfaces=surfaces, materials=[],
                details=dict(format='FORM local geometry', vertices=len(vertices), triangles=len(surfaces)),
                note='Local geometry with available face and vertex colors; object transforms, textures and animation are separate.',
                settings=asset['preview_settings'])
