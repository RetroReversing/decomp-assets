"""Only submitted tasks with uniquely matched complete vertices produce meshes."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_variable_lz_models as models
from tests.test_runtime_variable_lz import fixture, pack


def mesh_fixture():
    image, ram, task = fixture()
    vertices = b''.join(struct.pack('>3hH2h4B', x, y, z, 0, i*11, i*13, 120+i, 90+i, 60+i, 255)
                        for i, (x, y, z) in enumerate(((-50, 0, 0), (50, 31, 0), (50, -31, 31), (50, -31, -31))))
    raw = vertices + bytes(range(64))
    image[0x1084:0x1084+len(pack(raw))] = pack(raw)
    ram[0x800:0x840] = vertices
    commands = [(0x01004008, 0x800), (0x05000204, 0), (0x05000206, 0),
                (0x05000406, 0), (0xdf000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>II', ram, 0x100+i*8, *command)
    struct.pack_into('>II', task, 48, 0x100, len(commands)*8)
    return image, ram, task


def test_reached_compressed_mesh_renders_and_checks_resource():
    image, ram, task = mesh_fixture()
    asset, = models.regions(image, [(ram, task)])
    assert (asset['vertices'], asset['triangles']) == (4, 3)
    assert n64.preview(image, asset, {})['media'] == 'model'
    image[asset['offset']+3] ^= 1
    with pytest.raises(formats.AssetError):
        models.preview(image, asset, {})


def test_rejects_changed_or_ambiguous_vertices_and_invalid_task():
    image, ram, task = mesh_fixture()
    ram[0x810] ^= 1
    assert not models.regions(image, [(ram, task)])
    image, ram, task = mesh_fixture()
    image[0x110c:0x110c+len(pack(bytes(ram[0x800:0x840])+bytes(range(64))))] = pack(bytes(ram[0x800:0x840])+bytes(range(64)))
    assert not models.regions(image, [(ram, task)])
    image, ram, task = mesh_fixture()
    task[3] = 2
    assert not models.regions(image, [(ram, task)])
