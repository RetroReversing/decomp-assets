import struct
import zlib

import pytest

from decompassets import formats
from decompassets.n64 import runtime_zlib_models as models


def fixture():
    vertices = b''.join(struct.pack('>3hH2h4B', x, y, z, 0, i*11, i*13, 120+i, 90+i, 60+i, 0)
                        for i, (x, y, z) in enumerate(((-50, 0, 0), (50, 31, 0), (50, -31, 31), (50, -31, -31))))
    image = bytearray(4096)
    packed = zlib.compress(vertices)
    image[0x500:0x500+len(packed)] = packed
    ram = bytearray(4096)
    ram[0x100:0x140] = vertices
    for i in range(4):
        ram[0x10f+16*i] = 128  # the game sets alpha on the captured vertices
    task = [1, 0, 0x80000080, 0x100, 0x80000088, 0x1000, 0x80000090, 0x100,
            0, 0, 0, 0, 0x80000200, 0, 0, 0]
    struct.pack_into('>16I', ram, 0x20, *task)
    root = [(0x06000000, 0x80000300), (0xb8000000, 0)]
    child = [(0xe7000000, 0), (0x04300040, 0x80000100), (0xbf000000, 0x00000a14),
             (0xbf000000, 0x00000a1e), (0xbf000000, 0x0000141e), (0xb8000000, 0)]
    for start, commands in ((0x200, root), (0x300, child)):
        for i, pair in enumerate(commands):
            struct.pack_into('>II', ram, start+i*8, *pair)
    return image, ram, packed


def test_zlib_vertices_match_runtime_alpha_and_preview():
    image, ram, _ = fixture()
    asset, = models.regions(image, [ram])
    assert (asset['vertices'], asset['triangles']) == (4, 3)
    assert models.preview(image, asset, {})['triangles'] == 3
    image[asset['offset']+4] ^= 1
    with pytest.raises(formats.AssetError):
        models.preview(image, asset, {})


def test_vertex_mismatch_duplicate_stream_and_unreached_list_are_rejected():
    image, ram, packed = fixture()
    ram[0x110] ^= 1
    assert not models.regions(image, [ram])
    image, ram, packed = fixture()
    image[0x700:0x700+len(packed)] = packed
    assert not models.regions(image, [ram])
    image, ram, _ = fixture()
    struct.pack_into('>I', ram, 0x200, 0xb8000000)
    assert not models.regions(image, [ram])
