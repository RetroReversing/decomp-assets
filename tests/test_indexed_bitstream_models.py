import struct

import pytest

from decompassets import formats
from decompassets.n64 import indexed_bitstream_models as models


def fixture():
    points = ((-50, 0, 0), (50, 31, 0), (50, -31, 31), (50, -31, -31))
    vertices = b''.join(struct.pack('>3hH2h4B', x, y, z, 0, i, i, 80+i, 90+i, 100+i, 255)
                        for i, (x, y, z) in enumerate(points))
    commands = [(0x01004008, 0x04000000), (0x06000204, 0x00000206),
                (0x05000406, 0), (0xdf000000, 0)]
    data = struct.pack('>I', len(points))+vertices+struct.pack('>I', len(commands))
    data += b''.join(struct.pack('>II', *pair) for pair in commands)
    bits = '00001001'+'00001000'+''.join('1'+format(x, '08b') for x in data)+'0'+'0'*9
    bits += '0'*(-len(bits) % 8)
    packed = int(bits, 2).to_bytes(len(bits)//8, 'big')
    start = 4+3*28
    def record(name, kind, offset, size):
        return name.encode().ljust(19, b'\0')+bytes([kind])+struct.pack('>II', offset, size)
    return (struct.pack('>I', 3)+record('ROOT', 0, 0, 0)+record('shape.bdl', 2, start, len(data))
            +record('tail.bin', 1, start+len(packed), 1)+packed+b'\0')


def test_structured_mesh_preview_and_changed_source():
    image = fixture()
    asset, = models.regions(image)
    assert asset['confidence'] == 'inferred' and len(asset['meshes']) == 1
    assert models.preview(image, asset, {})['triangles'] == 3
    changed = bytearray(image)
    changed[asset['offset']+2] ^= 1
    with pytest.raises(formats.AssetError):
        models.preview(bytes(changed), asset, {})


def test_truncated_and_nonclosed_models_are_rejected():
    image = fixture()
    assert not models._meshes(b'\0'*8, lambda: None)
    assert not models.regions(image[:-8])
