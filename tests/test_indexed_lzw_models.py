"""Compressed models require bounded object, auxiliary and quad counts."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import indexed_lzw_models as models


def fixture():
    raw = bytearray(24+72+36)
    struct.pack_into('>3I', raw, 0, 0xaabbccdd, 1, 1)
    struct.pack_into('>2I', raw, 24, 1, 0xffffffff)
    for i, point in enumerate(((0, 0, 0), (100, 0, 0), (100, 50, 0), (0, 50, 0))):
        struct.pack_into('>hhh', raw, 96+8*i, *point)
    bits = ''.join(f'{code:09b}' for code in (256, *raw, 257))
    bits += '0' * (-len(bits) % 8)
    packed = len(raw).to_bytes(4, 'big') + bytes(int(bits[i:i+8], 2) for i in range(0, len(bits), 8))
    image = bytearray(0x3000)
    for i in range(8):
        start = 0x1000+i*0x200
        struct.pack_into('>3I', image, 0x100+i*12, start, start+0x200, 1)
        image[start:start+len(packed)] = packed
    return image, raw


def test_bounded_quad_model_preview():
    image, _ = fixture()
    asset = models.regions(image)[0]
    preview = n64.preview(image, asset, {})
    assert preview['vertices'] == [(0, 0, 0), (100, 0, 0), (100, 50, 0), (0, 50, 0)]
    assert preview['triangles'] == 2
    image[asset['offset']+6] ^= 1
    with pytest.raises(formats.AssetError):
        models.preview(image, asset, {})


def test_rejects_wrong_counts_pointers_and_truncated_quads():
    _, raw = fixture()
    assert len(models._objects(raw)) == 1
    damaged = bytearray(raw)
    struct.pack_into('>I', damaged, 8, 2)
    assert not models._objects(damaged)
    damaged = bytearray(raw)
    struct.pack_into('>I', damaged, 28, 0)
    assert not models._objects(damaged)
    assert not models._objects(raw[:-1])
