"""Captured materials require checked geometry, pixels and palettes."""
import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_paired_ci8_view as paired
from decompassets.n64 import runtime_rnc_f3dlx_view as view


def test_ci8_material_capture_checks_palette_and_sampler(monkeypatch):
    ram = bytes(range(256))*5
    row = dict(fmt='ci8', width=8, height=8, bytes=64, address=128, space=128,
               palette_space=128, palette_address=256, palette_entries=256, palette_format='rgba5551-be',
               swapped=False, shift_s=0, shift_t=0, wrap_s=2, wrap_t=2, mask_s=3, mask_t=3, draw_at=80)
    monkeypatch.setattr(view.display_lists, '_textures', lambda *a, **k: [row])
    assert not view._draw_materials(ram, bytes(100))  # Existing CI4 callers keep their original scope.
    tile, = view._draw_materials(ram, bytes(100), formats_allowed=('ci8',)).values()
    assert len(tile[0]) == 64 and len(tile[1]) == 512
    for change in ({'palette_entries': 16}, {'palette_address': len(ram)-511}, {'shift_s': 1},
                   {'wrap_s': 0, 'wrap_t': 2, 'mask_s': 3}):
        monkeypatch.setattr(view.display_lists, '_textures', lambda *a, change=change, **k: [dict(row, **change)])
        assert not view._draw_materials(ram, bytes(100), formats_allowed=('ci8',))


def fixture(monkeypatch):
    points = [struct.pack('>hhhHhhBBBB', *p, 0, 32, 64, 255, 128, 64, 255)
              for p in ((0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10))]
    matrix = (1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 5, 0, 0, 1)
    vertices = [(p, matrix, (32768, 32768), False, True) for p in points]
    pixels = bytes(range(64))
    palette = b''.join(struct.pack('>H', (i << 8) | 1) for i in range(256))
    tile = (pixels, palette, 8, 8, 'rgba5551-be', 'clamp')
    group = [(tuple(vertices[i] for i in face), tile) for face in ((0, 1, 2), (0, 2, 3), (0, 3, 1))]
    monkeypatch.setattr(view, 'observations', lambda *args, **kwargs: [group])
    decoded = {0: b'geometry'+b''.join(points), 100: b'texture'+pixels+palette}
    monkeypatch.setattr(paired.paired_resources, 'unpack_asset', lambda image, asset: decoded.get(asset['offset']))
    image = bytes(200)
    assets = [dict(offset=0, size=4, layout='paired-resource-models'),
              dict(offset=100, size=4, layout='paired-resource-textures')]
    return image, assets, decoded


def test_task_material_requires_and_rechecks_both_decoded_resources(monkeypatch):
    image, assets, decoded = fixture(monkeypatch)
    result, = paired.regions(image, [b'ram'], assets)
    preview = paired.preview(image, result, {'mesh': 0})
    assert preview['triangles'] == 3
    assert not result['truncated'] and 'capture limit' not in preview['note']
    assert (5, 0, 0) in preview['vertices']
    assert len(preview['materials']) == 1 and preview['materials'][0]['state'] == 'linked'
    assert all(face['material'] == 0 for face in preview['surfaces'])
    assert preview['surfaces'][0]['uv'][0] == [0.0625, 0.125]
    decoded[100] = decoded[100][:-1] + bytes([decoded[100][-1] ^ 1])
    with pytest.raises(formats.AssetError):
        paired.preview(image, result, {'mesh': 0})
    assert not paired.regions(image, [b'ram'], assets)


def test_unmatched_or_ambiguous_sources_do_not_claim_a_material(monkeypatch):
    image, assets, decoded = fixture(monkeypatch)
    assert not paired.regions(image, [b'ram'], assets[:1])
    asset, = paired.regions(image, [b'ram'], assets)
    decoded[0] = b'not the captured vertices'
    assert not paired.regions(image, [b'ram'], assets)
    with pytest.raises(formats.AssetError):
        paired.preview(image, asset, {'mesh': 0})


def test_captured_views_have_a_global_mesh_budget(monkeypatch):
    image, assets, decoded = fixture(monkeypatch)
    assets.append(dict(offset=120, size=4, layout='paired-resource-models'))
    decoded[120] = decoded[0]
    monkeypatch.setattr(paired, '_MAX_MESHES', 1)
    rows = paired.regions(image, [b'ram'], assets)
    assert sum(len(row['meshes']) for row in rows) == 1
    assert all(row['meshes'] for row in rows)
    assert rows[0]['meshes'][0]['source_count'] == 2
    assert rows[0]['truncated'] is True
    assert 'capture limit was reached' in paired.preview(image, rows[0], {'mesh': 0})['note']


def test_distinct_views_precede_copies_for_ambiguous_sources(monkeypatch):
    image, assets, decoded = fixture(monkeypatch)
    group, = view.observations([])
    changed = []
    for face, tile in group:
        moved = []
        for vertex in face:
            matrix = list(vertex[1])
            matrix[12] += 10
            moved.append((vertex[0], tuple(matrix), *vertex[2:]))
        changed.append((tuple(moved), tile))
    monkeypatch.setattr(view, 'observations', lambda *args, **kwargs: [group, changed])
    assets.append(dict(offset=120, size=4, layout='paired-resource-models'))
    decoded[120] = decoded[0]
    monkeypatch.setattr(paired, '_MAX_MESHES', 2)
    rows = paired.regions(image, [b'ram'], assets)
    meshes = [mesh for row in rows for mesh in row['meshes']]
    assert len(meshes) == 2
    assert {mesh['matrices'][0][12] for mesh in meshes} == {5, 15}
    assert all(mesh['source_count'] == 2 for mesh in meshes)
    assert all(row['truncated'] for row in rows)
    monkeypatch.setattr(paired, '_MAX_MESHES', 4)
    rows = paired.regions(image, [b'ram'], assets)
    assert len(rows) == 2
    assert all(len(row['meshes']) == 2 and not row['truncated'] for row in rows)


def test_captured_views_keep_distinct_texture_scales_and_vertex_color_state(monkeypatch):
    image, assets, _ = fixture(monkeypatch)
    original, = view.observations([])

    def state(scale, colors):
        return [(tuple((vertex[0], vertex[1], scale, False, colors) for vertex in face), tile)
                for face, tile in original]

    monkeypatch.setattr(view, 'observations', lambda *args, **kwargs: [
        original, state((16384, 32768), True), state((32768, 32768), False), original,
    ])
    asset, = paired.regions(image, [b'ram'], assets)
    assert len(asset['meshes']) == 3
    first, scaled, uncolored = [paired.preview(image, asset, {'mesh': i}) for i in range(3)]
    assert scaled['surfaces'][0]['uv'][0][0] == first['surfaces'][0]['uv'][0][0] / 2
    assert first['surfaces'][0]['colors'][0] != uncolored['surfaces'][0]['colors'][0]


def test_more_than_128_distinct_captures_remain_available(monkeypatch):
    image, assets, _ = fixture(monkeypatch)
    original, = view.observations([])
    groups = []
    for offset in range(129):
        group = []
        for face, tile in original:
            moved = []
            for vertex in face:
                matrix = list(vertex[1])
                matrix[12] += offset
                moved.append((vertex[0], tuple(matrix), *vertex[2:]))
            group.append((tuple(moved), tile))
        groups.append(group)
    monkeypatch.setattr(view, 'observations', lambda *args, **kwargs: groups)
    asset, = paired.regions(image, [b'ram'], assets)
    assert len(asset['meshes']) == 129 and not asset['truncated']
    assert paired.preview(image, asset, {'mesh': 128})['triangles'] == 3


def test_task_material_can_use_a_checked_directory_member_without_a_static_texture(monkeypatch):
    image, assets, decoded = fixture(monkeypatch)
    monkeypatch.setattr(paired.paired_resources, 'directories', lambda image, check: iter([(64, [(100, 4)])]))
    monkeypatch.setattr(paired.paired_resources, 'unpack', lambda image, offset, size: decoded.get(offset))
    asset, = paired.regions(image, [b'ram'], assets[:1])
    material, = asset['meshes'][0]['materials']
    assert material['directory'] == 64
    assert paired.preview(image, asset, {'mesh': 0})['materials'][0]['state'] == 'linked'
    monkeypatch.setattr(paired.paired_resources, 'directories', lambda image, check: iter([]))
    with pytest.raises(formats.AssetError):
        paired.preview(image, asset, {'mesh': 0})


def test_directory_budget_keeps_already_verified_views_and_reports_limit(monkeypatch):
    image, assets, decoded = fixture(monkeypatch)
    monkeypatch.setattr(paired, '_MAX_RESOURCES', 2)
    monkeypatch.setattr(paired.paired_resources, 'directories', lambda image, check: iter([(64, [(120, 4)])]))
    monkeypatch.setattr(paired.paired_resources, 'unpack', lambda image, offset, size: decoded.get(offset))
    asset, = paired.regions(image, [b'ram'], assets)
    assert asset['truncated'] is True
    assert 'capture limit' in paired.preview(image, asset, {'mesh': 0})['note']
