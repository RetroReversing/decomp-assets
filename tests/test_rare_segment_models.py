"""Compressed segmented local models and their custom triangle commands."""
import struct
import zlib

import pytest

from decompassets import formats
from decompassets.n64 import preview
from decompassets.n64 import rare_segment_models as models


def model():
    data = bytearray(0x180)
    def word(at, value):
        struct.pack_into('>I', data, at, value)
    word(0, 0x05000020)
    struct.pack_into('>H', data, 0x20, 2)
    word(0x24, 0x05000050)
    word(0x34, 0x05000060)
    struct.pack_into('>H', data, 0x60, 24)
    word(0x64, 0x05000080)
    word(0x80, 0x050000a0)
    word(0x8c, 0x05000120)
    struct.pack_into('>H', data, 0x90, 3)
    struct.pack_into('>II', data, 0xa0, 0x04200024, 0x04000000)
    struct.pack_into('>II', data, 0xa8, 0xb1000002, 0x00000010)
    struct.pack_into('>II', data, 0xb0, 0xb8000000, 0)
    for index, xyz in enumerate(((0, 0, 0), (10, 0, 0), (0, 10, 0))):
        struct.pack_into('>hhh', data, 0x120+12*index, *xyz)
    return bytes(data)


def compressed(data):
    stream = zlib.compressobj(wbits=-15)
    return b'\x11\x73' + len(data).to_bytes(3, 'big') + stream.compress(data) + stream.flush()


def test_discovers_compressed_model_and_previews_triangle():
    data = compressed(model())
    image = b'\x00'*16 + data + b'\xff'*16
    assets = models.regions(image)
    assert len(assets) == 1
    assert assets[0]['offset'] == 16
    result = preview(image, assets[0], {'mesh': 0})
    assert result['vertices'] == [[0, 0, 0], [10, 0, 0], [0, 10, 0]]
    assert result['surfaces'][0]['indices'] == [0, 1, 2]
    assert result['triangles'] == 1
    with pytest.raises(formats.AssetError):
        preview(image, assets[0], {'mesh': 1})


def test_rejects_missing_vertices_and_changed_payload():
    data = bytearray(model())
    struct.pack_into('>I', data, 0xa4, 0x0400ffff)
    assert not models.meshes(bytes(data))
    image = b'\0'*16 + compressed(model()) + b'\xff'*16
    asset = models.regions(image)[0]
    changed = bytearray(image)
    changed[16] = 0
    with pytest.raises(formats.AssetError):
        models.preview(bytes(changed), asset, {})
    data = bytearray(model())
    struct.pack_into('>II', data, 0xa8, 0x06000000, 0x050000a0)
    assert not models.meshes(bytes(data))
