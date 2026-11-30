"""Captured task geometry must be backed by the same loaded EDL resource."""
import struct
import zlib

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_edl_models, runtime_packed_graphics

from .test_runtime_deflate_models import fixture


def sample():
    image, ram = fixture()
    data = bytearray(zlib.decompress(image[0x100:], -15))
    points = ((1, 2, 3), (101, 2, 3), (1, 102, 3), (1, 2, 103))
    for i, point in enumerate(points):
        struct.pack_into('>3h', data, 0x100+i*16, *point)
    data[0x140:0x180] = bytes(range(64))
    ram[0x2000:0x2300] = data
    struct.pack_into('>I', ram, 0x2204, 0x80002100)
    struct.pack_into('>II', ram, 0x2208, 0xe7000000, 0)
    block = b'EDL\x80' + struct.pack('>II', len(data)+12, len(data)) + data
    return bytes(0x100)+block, ram


def test_task_geometry_matches_loaded_resource_and_previews():
    image, ram = sample()
    assets = runtime_packed_graphics.regions(image, [ram])
    asset = next(a for a in assets if a.get('layout') == runtime_edl_models.LAYOUT)
    result = n64.preview(image, asset, {})
    assert len(result['vertices']) == 4 and result['triangles'] == 4
    assert 'generated attributes' in result['note']
    damaged = bytearray(image)
    damaged[0x110] ^= 1
    with pytest.raises(formats.AssetError):
        n64.preview(damaged, asset, {})


def test_unreached_or_changed_vertex_is_not_exposed():
    image, ram = sample()
    for offset in (0x804, 0x2100):
        changed = bytearray(ram)
        changed[offset] ^= 1
        assert not any(a.get('layout') == runtime_edl_models.LAYOUT
                       for a in runtime_packed_graphics.regions(image, [changed]))


def test_generated_task_faces_require_unique_positions_and_loaded_resource():
    data = bytearray(range(256))
    points = ((1, 2, 3), (101, 2, 3), (1, 102, 3), (1, 2, 103))
    vertices = []
    for index, point in enumerate(points):
        at = 40+index*12
        struct.pack_into('>3h', data, at, *point)
        vertices.append(bytes(data[at:at+6])+bytes(10))
    group = [tuple(vertices[i] for i in face) for face in ((0, 1, 2), (0, 1, 3), (0, 2, 3))]
    ram = bytes(0x100)+bytes(data)+bytes(0x100)
    points = {v[:6] for v in vertices}
    meshes = runtime_edl_models.task_meshes(bytes(data), [(ram, [group], points)], lambda: None)
    assert len(meshes) == 1 and meshes[0]['triangles'] == 3
    changed = bytearray(data)
    changed[40] ^= 1
    assert not runtime_edl_models.task_meshes(bytes(changed), [(ram, [group], points)], lambda: None)
    duplicate = ram + bytes(data)
    assert not runtime_edl_models.task_meshes(bytes(data), [(duplicate, [group], points)], lambda: None)
