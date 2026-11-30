import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rnc_f3dlx_models as model


def vertex(x, y, z):
    return struct.pack('>hhhHhhBBBB', x, y, z, 0, 0, 0, 255, 255, 255, 255)


def captured(group, color=False):
    return [tuple((vertex, color) for vertex in face) for face in group]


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
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [captured(group)])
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
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [captured([(a, b, c), (a, c, d), (a, d, b)])])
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
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [captured(common), captured(unique)])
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
    monkeypatch.setattr(model, 'observations', lambda *_args, **_kwargs: [captured([(a, b, c), (b, d, c), (a, c, d)])])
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


def test_only_unlit_unfogged_vertex_colours_are_shown(monkeypatch):
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    points = [p[:12]+bytes((10+i, 20+i, 30+i, 200+i)) for i, p in enumerate(points)]
    ram = bytearray(512)
    ram[:4] = b'\0\0\0\1'
    ram[128:192] = b''.join(points)
    load = 0x04000000 | (4 << 10) | (4*16-1)
    triangle = (0xb1000204, 0x00000206)
    commands = b''.join(struct.pack('>II', *x) for x in [
        (0xb6000000, 0x30000), (load, 0x80000080), triangle, triangle, (0xb8000000, 0)])
    monkeypatch.setattr(model.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(model.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    image = bytearray(128)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 64, 1)
    monkeypatch.setattr(model.rnc, 'unpack_at', lambda *_args, **_kwargs: (b''.join(points), 19))
    asset, = model.regions(bytes(image), [ram])
    preview = model.preview(bytes(image), asset, {'mesh': 0})
    assert preview['surfaces'][0]['colors'][0] == [10, 20, 30, 200]
    assert preview['has_vertex_colors'] is True
    assert 'lighting and fog were disabled' in preview['note']
    # Lighting interprets those same bytes as normals; never claim them as colours.
    commands = commands[:8] + struct.pack('>II', 0xb7000000, 0x20000) + commands[8:]
    asset, = model.regions(bytes(image), [ram])
    preview = model.preview(bytes(image), asset, {'mesh': 0})
    assert preview['surfaces'][0]['colors'][0] == [255, 255, 255, 255]
    assert 'has_vertex_colors' not in preview


def test_quad_triangles_and_conditional_cull_are_handled(monkeypatch):
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    ram = bytearray(512)
    ram[:4] = b'\0\0\0\1'
    ram[128:192] = b''.join(points)
    load = 0x04000000 | (4 << 10) | (4*16-1)
    quad = (0xb5000000, 0x00020406)
    commands = b''.join(struct.pack('>II', *x) for x in [(load, 0x80000080), quad, quad, (0xb8000000, 0)])
    monkeypatch.setattr(model.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(model.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    groups = model.observations([ram])
    assert len(groups) == 1 and len(groups[0]) == 4
    commands = commands[:8] + struct.pack('>II', 0xbe000000, 0) + commands[8:]
    assert model.observations([ram]) == []


def test_forced_matrix_prevents_combining_cached_vertex_generations(monkeypatch):
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    ram = bytearray(512)
    ram[:4] = b'\0\0\0\1'
    ram[128:192] = b''.join(points)
    load_all = 0x04000000 | (4 << 10) | (4*16-1)
    load_one = 0x04000000 | (2 << 17) | (1 << 10) | 15
    triangle = (0xb1000204, 0x00000206)
    commands = b''.join(struct.pack('>II', *x) for x in [
        (load_all, 0x80000080), (0x039e0010, 0x80000100), (load_one, 0x800000a0),
        triangle, triangle, (0xb8000000, 0)])
    monkeypatch.setattr(model.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(model.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    assert model.observations([ram]) == []
