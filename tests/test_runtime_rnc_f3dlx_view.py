import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rnc_f3dlx_view as view


def vertex(x, y, z):
    return struct.pack('>hhhHhhBBBB', x, y, z, 0, 0, 0, 255, 255, 255, 255)


def matrix(ram, offset, translation):
    values = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, *translation, 1]
    for i, value in enumerate(values):
        struct.pack_into('>h', ram, offset+2*i, value)


def task(monkeypatch):
    ram = bytearray(1024)
    ram[:4] = b'\0\0\0\1'
    points = [vertex(0, 0, 0), vertex(10, 0, 0), vertex(0, 10, 0), vertex(0, 0, 10)]
    matrix(ram, 0x100, (0, 0, 0))
    matrix(ram, 0x140, (5, 0, 0))
    ram[0x180:0x1c0] = b''.join(points)
    load_all = 0x04000000 | (4 << 10) | (4*16-1)
    load_one = 0x04000000 | (2 << 17) | (1 << 10) | 15
    commands = b''.join(struct.pack('>II', *x) for x in [
        (0x01020040, 0x80000100), (load_all, 0x80000180),
        (0x01020040, 0x80000140), (load_one, 0x800001a0),
        (0xb1000204, 0x00000206), (0xb1000406, 0x00000602), (0xb8000000, 0)])
    monkeypatch.setattr(view.runtime_task_textures, '_task_info', lambda _, at: (64, 1) if at == 0 else None)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    return ram, points


def test_mixed_matrix_vertices_are_reconstructed_in_shared_view_space(monkeypatch):
    ram, points = task(monkeypatch)
    groups = view.observations([ram])
    assert len(groups) == 1 and len(groups[0]) == 4
    all_vertices = {item for face in groups[0] for item in face}
    transformed = {view._point(*item) for item in all_vertices}
    assert (5, 10, 0) in transformed
    assert (0, 0, 10) in transformed
    assert {item[0] for item in all_vertices} == set(points)


def test_checked_resource_preview_rejects_changed_geometry(monkeypatch):
    ram, points = task(monkeypatch)
    image = bytearray(64)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 64, 1)
    raw = b''.join(points)
    monkeypatch.setattr(view.rnc, 'unpack_at', lambda *_args, **_kwargs: (raw, 19))
    asset, = view.regions(bytes(image), [ram])
    result = view.preview(bytes(image), asset, {'mesh': 0})
    assert result['triangles'] == 4
    assert (5, 10, 0) in result['vertices']
    assert 'view-space' in result['note']
    asset['meshes'][0]['matrices'][0] = [float('nan')]*16
    with pytest.raises(formats.AssetError):
        view.preview(bytes(image), asset, {'mesh': 0})


def test_matrix_math_and_unsupported_transform_are_conservative(monkeypatch):
    ram, _ = task(monkeypatch)
    a, b = view._matrix(ram, 0x100), view._matrix(ram, 0x140)
    assert view._multiply(a, b) == b
    assert view._point(vertex(1, 2, 3), b) == (6, 2, 3)
    assert view._matrix(ram, len(ram)-4) is None
    struct.pack_into('>h', ram, 0x100+6, 1)  # non-affine last column
    assert view._matrix(ram, 0x100) is None
    assert view.observations([ram]) == []


def test_quads_are_split_and_conditional_culling_is_not_guessed(monkeypatch):
    ram, _ = task(monkeypatch)
    old = view.runtime_task_textures._trace_f3dex1
    original = old(None)
    # Replace two TRI2 commands with two quads over the same mixed-matrix cache.
    quad = struct.pack('>II', 0xb5000000, 0x00020406)
    commands = original[:32] + quad*2 + original[48:]
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    groups = view.observations([ram])
    assert len(groups) == 1 and len(groups[0]) == 4
    commands = original[:32] + struct.pack('>II', 0xbe000000, 0) + original[32:]
    assert view.observations([ram]) == []


def test_vertex_modification_invalidates_original_cache(monkeypatch):
    ram, _ = task(monkeypatch)
    old = view.runtime_task_textures._trace_f3dex1
    original = old(None)
    # A later triangle referring to a modified slot cannot use its original ROM coordinates.
    commands = original[:32] + struct.pack('>II', 0xb2100004, 0) + original[32:]
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    assert view.observations([ram]) == []


def test_overlapping_local_and_view_meshes_remain_selectable(monkeypatch):
    from decompassets.n64 import runtime_packed_graphics, runtime_rnc_f3dlx_models

    ram, points = task(monkeypatch)
    image = bytearray(64)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 64, 1)
    monkeypatch.setattr(view.rnc, 'unpack_at', lambda *_args, **_kwargs: (b''.join(points), 19))
    captured, = view.regions(bytes(image), [ram])
    local = dict(captured, layout=runtime_rnc_f3dlx_models.LAYOUT, capture_schema=2,
                 meshes=[dict(name='Local', data=b''.join(points).hex(), faces=[[0, 1, 2], [0, 2, 3], [0, 3, 1]],
                              vertices=4, triangles=3, source_count=1)])
    combined, = runtime_packed_graphics._merge_f3dlx_models([local], [captured, captured])
    assert len(combined['meshes']) == 2
    assert 'matrices' not in combined['meshes'][0] and 'matrices' in combined['meshes'][1]
    result = runtime_rnc_f3dlx_models.preview(bytes(image), combined, {'mesh': 1})
    assert result['triangles'] == 4 and 'view-space' in result['note']


def test_matrix_push_multiply_and_pop_preserve_vertex_history(monkeypatch):
    ram, _ = task(monkeypatch)
    original = view.runtime_task_textures._trace_f3dex1(None)
    # Push and multiply the translated matrix onto identity, then pop it.
    commands = bytearray(original)
    struct.pack_into('>I', commands, 16, 0x01040040)
    commands = bytes(commands[:-8]) + struct.pack('>II', 0xbd000000, 0) + bytes(commands[32:48]) + bytes(commands[-8:])
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: commands)
    groups = view.observations([ram])
    assert len(groups) == 2 and all(len(group) == 4 for group in groups)
    assert all((5, 10, 0) in {view._point(*v) for face in group for v in face} for group in groups)


def test_materials_require_checked_texture_source_and_known_uv_state(monkeypatch):
    ram, points = task(monkeypatch)
    point = bytearray(points[0])
    struct.pack_into('>hh', point, 8, 64, -32)
    points[0] = bytes(point)
    ram[0x180:0x190] = points[0]
    original = view.runtime_task_textures._trace_f3dex1(None)
    state = struct.pack('>IIII', 0xb6000000, 0x40000, 0xbb000001, 0x80008000)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: state + original)
    pixels, palette = bytes([0x12]*8), bytes(range(32))
    tile = (pixels, palette, 4, 4, 'rgba5551-be', 'repeat')
    monkeypatch.setattr(view, '_draw_materials', lambda *_: {48: tile, 56: tile})
    image = bytearray(128)
    for at in (0, 64):
        image[at:at+4] = b'RNC\x01'
        struct.pack_into('>II', image, at+4, 64, 1)
    contents = {0: b''.join(points), 64: pixels+palette}
    monkeypatch.setattr(view.rnc, 'unpack_at', lambda _image, at, **_kwargs: (contents[at], 19))
    asset, = view.regions(bytes(image), [ram])
    result = view.preview(bytes(image), asset, {'mesh': 0})
    assert len(result['materials']) == 1
    original_image = result['materials'][0]['image']
    assert result['materials'][0]['image'].startswith('data:image/png;base64,')
    assert all(surface['material'] == 0 for surface in result['surfaces'])
    origin = result['vertices'].index((0, 0, 0))
    assert any(surface['uv'][surface['indices'].index(origin)] == [0.25, -0.125]
               for surface in result['surfaces'] if origin in surface['indices'])
    contents[64] = pixels+bytes(32)
    with pytest.raises(formats.AssetError):
        view.preview(bytes(image), asset, {'mesh': 0})
    # Captured palette edits may be displayed when most source colours agree.
    captured = palette[:2] + b'\xff'*4 + palette[6:24] + b'\xff'*8
    tile = (pixels, captured, 4, 4, 'rgba5551-be', 'repeat')
    contents[64] = pixels+palette
    variant, = view.regions(bytes(image), [ram])
    material = variant['meshes'][0]['materials'][0]
    assert material['captured_palette'] == captured.hex()
    result = view.preview(bytes(image), variant, {'mesh': 0})
    assert 'captured at runtime' in result['note']
    assert result['materials'][0]['image'] != original_image
    material['captured_palette'] = '00'
    with pytest.raises(formats.AssetError):
        view.preview(bytes(image), variant, {'mesh': 0})
    tile = (pixels, b'\xff'*32, 4, 4, 'rgba5551-be', 'repeat')
    unrelated, = view.regions(bytes(image), [ram])
    assert not unrelated['meshes'][0]['materials']
    # Generated texture coordinates cannot be derived from the packed vertices.
    contents[64] = pixels+palette
    generated = struct.pack('>IIII', 0xb7000000, 0x40000, 0xbb000001, 0x80008000)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: generated + original)
    asset, = view.regions(bytes(image), [ram])
    assert not asset['meshes'][0]['materials']


def test_merging_local_and_view_models_keeps_material_variants():
    from decompassets.n64 import runtime_packed_graphics

    common = dict(data='a', matrices=[[1, 0]], faces=[[0, 1, 2]], vertices=3, triangles=1,
                  uv_scales=[[32768, 32768]], face_materials=[0])
    local = dict(offset=1, size=2, digest='same', meshes=[], vertices=0, triangles=0)
    first = dict(local, meshes=[dict(common, materials=[dict(source=10)])])
    second = dict(local, meshes=[dict(common, materials=[dict(source=20)])])
    result, = runtime_packed_graphics._merge_f3dlx_models([local], [first, second, first])
    assert [m['materials'][0]['source'] for m in result['meshes']] == [10, 20]


def test_many_palette_variants_do_not_hide_a_unique_exact_source(monkeypatch):
    ram, points = task(monkeypatch)
    original = view.runtime_task_textures._trace_f3dex1(None)
    state = struct.pack('>IIII', 0xb6000000, 0x40000, 0xbb000001, 0x80008000)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: state + original)
    pixels, palette = bytes([0x12]*8), bytes(range(32))
    tile = (pixels, palette, 4, 4, 'rgba5551-be', 'repeat')
    monkeypatch.setattr(view, '_draw_materials', lambda *_: {48: tile, 56: tile})
    image = bytearray(64*20)
    contents = {0: b''.join(points)}
    for i in range(20):
        at = 64*i
        image[at:at+4] = b'RNC\x01'
        struct.pack_into('>II', image, at+4, 64, 1)
        if i:
            contents[at] = pixels + (palette if i == 19 else palette[:20] + b'\xff'*12)
    monkeypatch.setattr(view.rnc, 'unpack_at', lambda _image, at, **_kwargs: (contents[at], 19))
    asset, = view.regions(bytes(image), [ram])
    material, = asset['meshes'][0]['materials']
    assert material['source'] == 19*64
    assert material['source_count'] == 1
    assert 'captured_palette' not in material
    # Ambiguous exact sources must not be replaced with a weaker variant.
    for i in range(1, 19):
        contents[64*i] = pixels + palette
    contents[19*64] = pixels + palette[:20] + b'\xff'*12
    asset, = view.regions(bytes(image), [ram])
    assert not asset['meshes'][0]['materials']


def test_single_matrix_mesh_is_added_only_with_a_checked_texture(monkeypatch):
    ram, points = task(monkeypatch)
    original = bytearray(view.runtime_task_textures._trace_f3dex1(None))
    struct.pack_into('>I', original, 20, 0x80000100)  # Both vertex loads use the same matrix.
    state = struct.pack('>IIII', 0xb6000000, 0x40000, 0xbb000001, 0x80008000)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: state + original)
    pixels, palette = bytes([0x12]*8), bytes(range(32))
    tile = (pixels, palette, 4, 4, 'rgba5551-be', 'repeat')
    monkeypatch.setattr(view, '_draw_materials', lambda *_: {48: tile, 56: tile})
    image = bytearray(128)
    for at in (0, 64):
        image[at:at+4] = b'RNC\x01'
        struct.pack_into('>II', image, at+4, 64, 1)
    contents = {0: b''.join(points), 64: pixels+palette}
    monkeypatch.setattr(view.rnc, 'unpack_at', lambda _image, at, **_kwargs: (contents[at], 19))
    asset, = view.regions(bytes(image), [ram])
    result = view.preview(bytes(image), asset, {'mesh': 0})
    assert result['materials'] and all(face['material'] == 0 for face in result['surfaces'])
    assert len({tuple(matrix) for matrix in asset['meshes'][0]['matrices']}) == 1
    contents[64] = bytes(40)
    assert not view.regions(bytes(image), [ram])


def test_single_matrix_candidates_do_not_displace_mixed_groups(monkeypatch):
    ram, _ = task(monkeypatch)
    mixed = view.runtime_task_textures._trace_f3dex1(None)
    single = bytearray(mixed)
    struct.pack_into('>I', single, 20, 0x80000100)
    state = struct.pack('>IIII', 0xb6000000, 0x40000, 0xbb000001, 0x80008000)
    other = bytearray(ram)
    monkeypatch.setattr(view.runtime_task_textures, '_task_info',
                        lambda snapshot, at: (1 if snapshot is ram else 2, 1) if at == 0 else None)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1',
                        lambda _ram, at, *_args, **_kwargs: state+(single if at == 1 else mixed))
    monkeypatch.setattr(view, '_draw_materials', lambda *_: {48: ('tile',)})
    monkeypatch.setattr(view, '_MAX_GROUPS', 1)
    groups = view.observations([ram, other], include_materials=True, include_single=True)
    assert len(groups) == 1
    assert len({vertex[1] for face, _ in groups[0] for vertex in face}) == 2


def test_view_colors_require_lighting_and_fog_disabled_at_vertex_load(monkeypatch):
    ram, points = task(monkeypatch)
    point = bytearray(points[0])
    point[12:16] = bytes((20, 80, 160, 255))
    points[0] = bytes(point)
    ram[0x180:0x190] = points[0]
    original = view.runtime_task_textures._trace_f3dex1(None)
    state = struct.pack('>II', 0xb6000000, 0x30000)
    monkeypatch.setattr(view.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: state + original)
    image = bytearray(64)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 64, 1)
    monkeypatch.setattr(view.rnc, 'unpack_at', lambda *_args, **_kwargs: (b''.join(points), 19))
    asset, = view.regions(bytes(image), [ram])
    result = view.preview(bytes(image), asset, {'mesh': 0})
    assert result['has_vertex_colors']
    assert any([20, 80, 160, 255] in face['colors'] for face in result['surfaces'])
    # Fog means the final shade cannot be reconstructed from vertex bytes.
    state = struct.pack('>IIII', 0xb6000000, 0x30000, 0xb7000000, 0x10000)
    asset, = view.regions(bytes(image), [ram])
    result = view.preview(bytes(image), asset, {'mesh': 0})
    assert not result['has_vertex_colors']
    assert all(color == [255, 255, 255, 255] for face in result['surfaces'] for color in face['colors'])
    asset['meshes'][0]['color_flags'][0] = 'yes'
    with pytest.raises(formats.AssetError):
        view.preview(bytes(image), asset, {'mesh': 0})
