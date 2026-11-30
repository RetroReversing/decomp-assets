"""Position arrays in a versioned compressed model pack.

The drawing commands and placement are not yet decoded; previews show local points.
"""
import struct

from .. import formats
from . import edl

LAYOUT = 'eurocom-edl-v11-points'


def meshes(data):
    if len(data) < 60 or data[:4] != b'v1.1' or struct.unpack_from('>I', data, 8)[0] != len(data):
        return []
    first = 24 + struct.unpack_from('>I', data, 24)[0]
    count, rem = divmod(first - 12, 24)
    if rem or not 3 <= count <= 256 or first > len(data):
        return []
    result = []
    last = first
    for i in range(count):
        entry = 12 + i * 24
        start = entry + 12 + struct.unpack_from('>I', data, entry + 12)[0]
        end = entry + 16 + struct.unpack_from('>I', data, entry + 16)[0]
        n, extra = divmod(end - start, 10)
        if start < last or end > len(data) or extra or not 3 <= n <= 1024 or end + 7 > len(data):
            return []
        # Each array is followed by a compact graphics command stream. The
        # first command is a known no-argument operation in related packs.
        if data[end] != 2:
            return []
        vertices = list(struct.iter_unpack('>3h4x', data[start:end]))
        if len(set(vertices)) < 3:
            return []
        result.append(dict(name=f'Part {i + 1} (points)', descriptor=entry, vertices=n, triangles=0))
        last = end + 1
    return result


def regions(image, blocks, check):
    result = []
    for offset, (_, stored, decoded) in sorted(blocks.items()):
        if decoded > formats.MAX_BYTES:
            continue
        check()
        try:
            data = edl.unpack(image, offset)
        except formats.AssetError:
            continue
        items = meshes(data)
        if items:
            result.append(dict(offset=offset, size=stored, kind='3d model', media='model', layout=LAYOUT,
                               confidence='validated', label='Compressed model points', meshes=items,
                               vertices=sum(m['vertices'] for m in items), triangles=0, nodes=0,
                               reason='Versioned records contain bounded local position arrays; drawing commands remain undecoded.',
                               preview_settings=dict(source='rom', format='auto', offset=offset)))
    return result


def preview(image, asset, selection):
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes']) - 1)
    data = edl.unpack(image, asset['offset'])
    items = meshes(data)
    if index >= len(items) or items[index] != asset['meshes'][index]:
        raise formats.AssetError('The model pack changed. Scan ROM Explorer again.')
    entry = items[index]['descriptor']
    start = entry + 12 + struct.unpack_from('>I', data, entry + 12)[0]
    vertices = list(struct.iter_unpack('>3h4x', data[start:start + items[index]['vertices'] * 10]))
    return dict(media='model', vertices=vertices, triangles=0, edges=[], points=list(range(len(vertices))),
                surfaces=[], materials=[], details=dict(format='Compressed model positions', vertices=len(vertices), triangles=0),
                note='Local points only; faces, materials, animation and runtime placement are not decoded.',
                settings=dict(format='auto', source='rom', offset=asset['offset'], mesh=index))
