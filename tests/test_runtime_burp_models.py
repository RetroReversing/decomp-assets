import struct
import zlib

import pytest

from decompassets import formats
from decompassets.n64 import runtime_burp_models as models


def fixture():
    data = bytearray(0x300)
    commands = [(0x04300040, 0x04000200), (0xbf000000, 0x00000a14),
                (0xbf000000, 0x00000a1e), (0xbf000000, 0x0000141e), (0xb8000000, 0)]
    for i, pair in enumerate(commands):
        struct.pack_into('>II', data, 0x100+i*8, *pair)
    vertices = b''.join(struct.pack('>3hH2h4B', x, y, z, 0, i*11, i*13, 120+i, 90+i, 60+i, 255)
                        for i, (x, y, z) in enumerate(((-50, 0, 0), (50, 31, 0), (50, -31, 31), (50, -31, -31))))
    data[0x200:0x240] = vertices
    comp = zlib.compressobj(wbits=-15)
    packed = comp.compress(data)+comp.flush()
    image = bytearray(0x500)
    image[:8] = b'Burp'+struct.pack('>I', 2)
    struct.pack_into('>5I', image, 8, len(data), len(packed), 0, 0x40, 0x04000000)
    struct.pack_into('>5I', image, 28, 0, 0, 0, (0x40+len(packed)+3)&~3, 0)
    image[0x40:0x40+len(packed)] = packed
    ram = bytearray(0x1000)
    task = [1, 0, 0x80000080, 0x100, 0x80000088, 0x1000, 0x80000090, 0x100,
            0, 0, 0, 0, 0x80000200, 0, 0, 0]
    struct.pack_into('>16I', ram, 0x20, *task)
    for i, pair in enumerate(((0xbc001006, 0x80000800), (0x06000000, 0x04000100), (0xb8000000, 0))):
        struct.pack_into('>II', ram, 0x200+i*8, *pair)
    ram[0x800:0xb00] = data
    return image, ram


def test_task_reached_compressed_mesh_and_preview():
    image, ram = fixture()
    asset, = models.regions(image, [ram])
    assert len(asset['meshes']) == 1
    assert models.preview(image, asset, {})['triangles'] == 3
    image[asset['offset']+2] ^= 1
    with pytest.raises(formats.AssetError):
        models.preview(image, asset, {})


def test_rejects_unreached_or_mutated_vertices_and_invalid_archive():
    image, ram = fixture()
    ram[0xa00] ^= 1
    assert not models.regions(image, [ram])
    image, ram = fixture()
    struct.pack_into('>I', ram, 0x200, 0xb8000000)
    assert not models.regions(image, [ram])
    image, ram = fixture()
    struct.pack_into('>I', image, 20, len(image)+100)
    assert not list(models.archives(image))
