import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rnc_f3dlx_models as model


def vertex(x, y, z):
    return struct.pack('>hhhHhhBBBB', x, y, z, 0, 0, 0, 255, 255, 255, 255)


def test_observations_preserve_cache_across_matrix(monkeypatch):
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    ram = bytearray(512)
    ram[0:4] = b'\0\0\0\1'
    ram[128:192] = b''.join(points)
    load = 0x04000000 | (4 << 10) | (4*16-1)
    tri = 0xb1000000 | (0 << 16) | (2 << 8) | 4
    commands = b''.join(struct.pack('>II', *x) for x in [
        (load, 0x80000080), (tri, 0x00000206), (0x01000000, 0),
        (tri, 0x00000206), (0xb8000000, 0)])
    monkeypatch.setattr(model.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(model.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    # Three triangle commands on each side of a matrix boundary.
    commands = commands[:8] + commands[8:16] * 2 + commands[16:24] + commands[24:32] * 2 + commands[32:]
    groups = model.observations([ram])
    assert len(groups) == 2
    assert all(len(group) == 4 for group in groups)


def test_full_resource_matching_discloses_ambiguity_and_checks_preview(monkeypatch):
    a, b, c, d = (vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10))
    group = [(a, b, c), (a, c, d), (a, d, b)]
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [group])
    image = bytearray(128)
    for start in (0, 64):
        image[start:start+4] = b'RNC\x01'
        struct.pack_into('>II', image, start+4, 64, 1)
    raw = a+b+c+d
    monkeypatch.setattr(model.rnc, 'unpack_at', lambda *_args, **_kwargs: (raw, 19))
    assets = model.regions(bytes(image), [b''])
    assert len(assets) == 2
    assert all(asset['meshes'][0]['source_count'] == 2 for asset in assets)
    result = model.preview(bytes(image), assets[0], {'mesh': 0})
    assert result['triangles'] == 3
    assert 'source is unknown' in result['note']
    del assets[0]['capture_schema']
    with pytest.raises(formats.AssetError, match='new scan'):
        model.preview(bytes(image), assets[0], {'mesh': 0})
    assets[0]['capture_schema'] = 2
    assets[0]['digest'] = 'changed'
    with pytest.raises(formats.AssetError):
        model.preview(bytes(image), assets[0], {'mesh': 0})


def test_incomplete_group_and_incomplete_source_scan_are_not_reported(monkeypatch):
    a, b, c, d = (vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10))
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [[(a, b, c), (a, c, d), (a, d, b)]])
    image = bytearray(128)
    for start in (0, 64):
        image[start:start+4] = b'RNC\x01'
        struct.pack_into('>II', image, start+4, 64, 1)
    monkeypatch.setattr(model.rnc, 'unpack_at', lambda *_args, **_kwargs: (a+b+c, 19))
    assert model.regions(bytes(image), [b'']) == []  # The fourth vertex is missing.
    monkeypatch.setattr(model.rnc, 'unpack_at', lambda *_args, **_kwargs: (a+b+c+d, 19))
    monkeypatch.setattr(model, '_MAX_SOURCES', 1)
    assert model.regions(bytes(image), [b'']) == []  # A truncated source list is not unique.


def test_source_overflow_skips_only_ambiguous_mesh(monkeypatch):
    a, b, c, d = (vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10))
    extra = vertex(10, 10, 10)
    common = [(a, b, c), (a, c, d), (a, d, b)]
    unique = [(a, b, extra), (a, extra, d), (a, d, b)]
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [common, unique])
    image = bytearray(128)
    for start in (0, 64):
        image[start:start+4] = b'RNC\x01'
        struct.pack_into('>II', image, start+4, 80, 1)
    monkeypatch.setattr(model, '_MAX_SOURCES', 1)
    monkeypatch.setattr(model.rnc, 'unpack_at', lambda _image, at, **_kwargs: (a+b+c+d+(extra if at == 0 else b''), 19))
    asset, = model.regions(bytes(image), [b''])
    assert len(asset['meshes']) == 1
    assert asset['meshes'][0]['source_count'] == 1
    assert asset['meshes'][0]['triangles'] == 3


def test_oblique_planar_faces_are_not_claimed_as_three_dimensional(monkeypatch):
    a, b, c, d = (vertex(0, 0, 0), vertex(10, 0, 10), vertex(0, 10, 10), vertex(10, 10, 20))
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [[(a, b, c), (b, d, c), (a, c, d)]])
    image = bytearray(64)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 64, 1)
    monkeypatch.setattr(model.rnc, 'unpack_at', lambda *_args, **_kwargs: (a+b+c+d, 19))
    assert model.regions(bytes(image), [b'']) == []


def test_malformed_triangle_header_discards_group(monkeypatch):
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    ram = bytearray(512)
    ram[:4] = b'\0\0\0\1'
    ram[128:192] = b''.join(points)
    load = 0x04000000 | (4 << 10) | (4*16-1)
    commands = b''.join(struct.pack('>II', *x) for x in [
        (load, 0x80000080), (0xb1000204, 0x00000206),
        (0xb1000204, 0x01000206), (0xb8000000, 0)])
    monkeypatch.setattr(model.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(model.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    assert model.observations([ram]) == []


def test_vertices_loaded_under_different_matrices_do_not_form_one_mesh(monkeypatch):
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    ram = bytearray(512)
    ram[:4] = b'\0\0\0\1'
    ram[128:192] = b''.join(points)
    load_all = 0x04000000 | (4 << 10) | (4*16-1)
    load_one = 0x04000000 | (2 << 17) | (1 << 10) | 15
    triangle = (0xb1000204, 0x00000206)
    commands = b''.join(struct.pack('>II', *x) for x in [
        (load_all, 0x80000080), (0x01000000, 0), (load_one, 0x800000a0),
        triangle, triangle, (0xb8000000, 0)])
    monkeypatch.setattr(model.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(model.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    assert model.observations([ram]) == []
