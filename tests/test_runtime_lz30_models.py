"""Packed source vertices and captured triangle slots must agree completely."""

import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_lz30_models as detector


def fixture(monkeypatch):
    points = [(0, 0, 0), (20, 3, 4), (2, 25, 6), (8, 9, 30)]
    vertices = b''.join(struct.pack('>hhhHhhBBBB', *point, 0, index*64, (index+1)*64, 20, 40, 60, 255)
                        for index, point in enumerate(points))
    ram = bytearray(4096)
    ram[0x400:0x404] = b'\0\0\0\1'
    ram[0x800:0x840] = vertices
    words = [(0x01004008, 0x80000800), (0x05000204, 0), (0x05000406, 0),
             (0x05000602, 0), (0xdf000000, 0)]
    commands = b''.join(struct.pack('>II', *word) for word in words)
    monkeypatch.setattr(detector.runtime_task_textures, '_task', lambda ram, at: 0x100 if at == 0x400 else None)
    monkeypatch.setattr(detector.runtime_task_textures, '_trace', lambda ram, start, check: commands)
    packed = detector._packed(vertices)
    encoded = bytearray(len(packed).to_bytes(3, 'little') + b'\0')
    for index in range(0, len(packed), 30):
        encoded.extend(bytes(4))
        encoded.extend(packed[index:index+30])
    image = bytes(64)+bytes(encoded)+bytes(8)
    monkeypatch.setattr(detector.lz30, 'descriptors', lambda *args, **kwargs: [(64, len(image)-8)])
    return image, bytes(ram)


def test_packed_source_and_runtime_triangles_preview(monkeypatch):
    image, ram = fixture(monkeypatch)
    assets = detector.regions(image, [ram])
    assert len(assets) == 1 and assets[0]['triangles'] == 3
    preview = n64.preview(image, assets[0], {})
    assert preview['media'] == 'model' and preview['triangles'] == 3
    assert 'colors are from runtime' in preview['note']
    changed = bytearray(image)
    changed[72] ^= 1
    with pytest.raises(AssetError):
        n64.preview(bytes(changed), assets[0], {})


def test_ambiguous_source_or_inexact_uv_is_not_promoted(monkeypatch):
    image, ram = fixture(monkeypatch)
    monkeypatch.setattr(detector.lz30, 'descriptors', lambda *args, **kwargs:
                        [(64, len(image)-8), (64, len(image)-8)])
    assert not detector.regions(image, [ram])
    changed = bytearray(ram)
    changed[0x809] |= 1
    assert not detector.observations([bytes(changed)])
