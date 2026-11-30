import hashlib
import struct

import pytest

from decompassets import formats, rnc
from decompassets.n64 import runtime_tiled_ci4 as tiled


def capture_fixture():
    pixels = bytes(range(128))
    palette = bytes(range(32))
    raw = pixels+palette
    ram = bytearray(2048)
    ram[256:256+len(raw)] = raw
    ram[256+len(pixels):256+len(pixels)+2] = b'\0\0'
    for i in range(4):
        struct.pack_into('>IIIH', ram, 600+32*i, 0x80000100+32*i, 0x80000180, 8, 8)
    return raw, ram


def test_requires_complete_pixels_palette_and_every_tile_descriptor():
    raw, ram = capture_fixture()
    assert tiled._capture(raw, ram) == (8, 8, bytes(ram[384:416]))
    ram[600+32*3+4] ^= 1
    assert tiled._capture(raw, ram) is None
    raw, ram = capture_fixture()
    ram[256+len(raw)-1] ^= 1
    assert tiled._capture(raw, ram) is None
    raw, ram = capture_fixture()
    ram[1024:1024+len(raw)-32] = raw[:-32]
    assert tiled._capture(raw, ram) is None


def test_rejects_ambiguous_descriptor_dimensions():
    raw, ram = capture_fixture()
    for i in range(4):
        struct.pack_into('>IIIH', ram, 800+32*i, 0x80000100+32*i, 0x80000180, 16, 4)
    assert tiled._capture(raw, ram) is None


def test_preview_rejects_changed_source_and_palette(monkeypatch):
    raw, ram = capture_fixture()
    image = bytes(range(200))
    monkeypatch.setattr(tiled, '_layout', lambda *_args: dict(end=40))
    monkeypatch.setattr(rnc, 'unpack_chunked', lambda *_args: raw)
    asset = dict(offset=0, size=40, step=2048, width=8, height=8, decoded_size=len(raw),
                 source_digest=hashlib.sha256(image[:40]).hexdigest(), decoded_digest=hashlib.sha256(raw).hexdigest(),
                 palette=bytes(ram[384:416]).hex(), textures=[{}]*4,
                 reason='Captured descriptors.', preview_settings=dict(source='rom', format='auto', offset=0))
    assert tiled.preview(image, asset, {'texture': 3})['media'] == 'image'
    changed = bytearray(image)
    changed[10] ^= 1
    with pytest.raises(formats.AssetError):
        tiled.preview(bytes(changed), asset, {'texture': 3})
    asset['palette'] = bytes(32).hex()
    with pytest.raises(formats.AssetError):
        tiled.preview(image, asset, {'texture': 3})
