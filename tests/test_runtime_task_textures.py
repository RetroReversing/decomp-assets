"""A captured graphics task must resolve its own segment state."""

import struct

from decompassets.n64 import runtime_task_textures


def fixture():
    ram = bytearray(0x5000)
    task, ucode, display = 0x400, 0x800, 0x1000
    for offset, value in ((0, 1), (8, 0x80000700), (16, 0x80000720), (24, 0x80000800),
                          (28, 0x100), (48, 0x80001000)):
        struct.pack_into('>I', ram, task+offset, value)
    name = b'RSP Gfx ucode F3DEX fifo 2.06\0'
    ram[ucode:ucode+len(name)] = name
    commands = [(0xdb060020, 0x2000), (0xdb060028, 0x3000),
                (0xfd500000, 0x08000000), (0xf5500000, 0x07018060),
                (0xe6000000, 0), (0xf3000000, 0x073ff200),
                (0xe7000000, 0), (0xf5400800, 0x00018060),
                (0xf2000000, 0x000fc0fc), (0xfd100000, 0x0a000000),
                (0xe8000000, 0), (0xf5000100, 0x07000000),
                (0xe6000000, 0), (0xf0000000, 0x0703c000),
                (0xe7000000, 0), (0x05000204, 0), (0xdf000000, 0)]
    for index, command in enumerate(commands):
        struct.pack_into('>II', ram, display+index*8, *command)
    ram[0x2000:0x2800] = bytes(range(256))*8
    ram[0x3000:0x3020] = bytes(range(32))
    return ram


def test_segmented_texture_and_palette_are_read_from_complete_task():
    ram = fixture()
    items = runtime_task_textures.observations([bytes(ram)])
    assert len(items) == 1
    pixels, palette, item = items[0]
    assert pixels == ram[0x2000:0x2800] and palette == ram[0x3000:0x3020]
    assert (item['fmt'], item['width'], item['height']) == ('ci4', 64, 64)


def test_incomplete_task_or_unknown_segment_yields_no_observation():
    ram = fixture()
    struct.pack_into('>I', ram, 0x1000, 0)
    assert not runtime_task_textures.observations([bytes(ram)])
    ram = fixture()
    struct.pack_into('>II', ram, 0x1000, 0xde010000, 0x80001000)
    assert not runtime_task_textures.observations([bytes(ram)])


def f3dex1_fixture():
    ram = fixture()
    ram[0x800:0x900] = bytes(0x100)
    name = b'RSP Gfx ucode F3DLX         1.23 Nintendo.\0'
    ram[0x800:0x800+len(name)] = name
    struct.pack_into('>II', ram, 0x1000, 0xbc002006, 0x2000)
    struct.pack_into('>II', ram, 0x1008, 0xbc002806, 0x3000)
    struct.pack_into('>II', ram, 0x1078, 0xb1000204, 0x04060000)
    struct.pack_into('>II', ram, 0x1080, 0xb8000000, 0)
    return ram


def test_f3dex1_segmented_texture_and_palette():
    ram = f3dex1_fixture()
    items = runtime_task_textures.observations([bytes(ram)])
    assert len(items) == 1
    pixels, palette, item = items[0]
    assert pixels == ram[0x2000:0x2800] and palette == ram[0x3000:0x3020]
    assert (item['fmt'], item['width'], item['height']) == ('ci4', 64, 64)
    assert runtime_task_textures._task(ram, 0x400) is None  # model tracer remains F3DEX2-only


def test_f3dex1_nested_calls_preserve_segments_and_must_complete():
    ram = f3dex1_fixture()
    body = ram[0x1010:0x1080]
    ram[0x1100:0x1100+len(body)] = body
    struct.pack_into('>II', ram, 0x1100+len(body), 0xb8000000, 0)
    struct.pack_into('>II', ram, 0x1010, 0x06000000, 0x80001100)
    struct.pack_into('>II', ram, 0x1018, 0xb8000000, 0)
    assert len(runtime_task_textures.observations([bytes(ram)])) == 1
    struct.pack_into('>II', ram, 0x1010, 0x06000000, 0x03000000)
    assert not runtime_task_textures.observations([bytes(ram)])


def test_f3dex1_can_resolve_vertices_without_changing_texture_traces():
    ram = f3dex1_fixture()
    struct.pack_into('>II', ram, 0x1010, 0x0400103f, 0x08000040)
    normal = runtime_task_textures._trace_f3dex1(ram, 0x1000, lambda: None)
    resolved = runtime_task_textures._trace_f3dex1(ram, 0x1000, lambda: None, resolve_vertices=True)
    assert struct.unpack_from('>I', normal, 20)[0] == 0x08000040
    assert struct.unpack_from('>I', resolved, 20)[0] == 0x80002040
    struct.pack_into('>I', ram, 0x1014, 0x09000040)
    unknown = runtime_task_textures._trace_f3dex1(ram, 0x1000, lambda: None, resolve_vertices=True)
    assert struct.unpack_from('>I', unknown, 20)[0] == 0xff000000


def test_complete_segmented_task_maps_texture_and_palette_to_cartridge():
    from decompassets.n64 import runtime_textures

    ram = fixture()
    pixels = bytes(ram[0x2000:0x2800])
    palette = bytes(ram[0x3000:0x3020])
    image = b'header'*16 + pixels + b'padding' + palette
    result = runtime_textures._task_regions(image, [bytes(ram)], lambda: None)
    assert len(result) == 1
    asset = result[0]
    assert (asset['offset'], asset['format'], asset['width'], asset['height']) == (96, 'ci4', 64, 64)
    assert asset['palette'] == palette.hex()
    assert runtime_textures.preview(image, asset, {})['media'] == 'image'
    assert not runtime_textures._task_regions(image + pixels, [bytes(ram)], lambda: None)
    assert not runtime_textures._task_regions(image.replace(palette, bytes(32)), [bytes(ram)], lambda: None)


def test_task_texture_rejects_missing_palette_swapped_or_inconsistent_load(monkeypatch):
    from decompassets.n64 import runtime_textures

    pixels = bytes(range(256))*8
    palette = bytes(range(32))
    item = dict(fmt='ci4', width=64, height=64, palette_format='rgba5551-be', swapped=False)
    image = b'header' + pixels + palette
    observations = [(pixels, palette, item)]
    monkeypatch.setattr(runtime_task_textures, 'observations', lambda snapshots, check: observations)
    assert len(runtime_textures._task_regions(image, [], lambda: None)) == 1
    observations[:] = [(pixels, None, item)]
    assert not runtime_textures._task_regions(image, [], lambda: None)
    observations[:] = [(pixels, palette, dict(item, swapped=True))]
    assert not runtime_textures._task_regions(image, [], lambda: None)
    observations[:] = [(pixels, palette, dict(item, width=32))]
    assert not runtime_textures._task_regions(image, [], lambda: None)


def test_task_texture_supports_ci8_with_a_complete_observed_palette(monkeypatch):
    from decompassets.n64 import runtime_textures

    pixels = bytes(range(256))*4
    palette = bytes(range(256))*2
    item = dict(fmt='ci8', width=32, height=32, palette_format='ia16', swapped=False)
    image = b'header' + pixels + b'pad' + palette
    monkeypatch.setattr(runtime_task_textures, 'observations', lambda snapshots, check: [(pixels, palette, item)])
    asset, = runtime_textures._task_regions(image, [], lambda: None)
    assert asset['palette_format'] == 'ia16'
    assert runtime_textures.preview(image, asset, {})['media'] == 'image'


def test_f3dex1_triangle_batches_follow_segments_and_vertex_cache():
    ram = f3dex1_fixture()
    commands = [(0xbc002006, 0x2000), (0x0400103f, 0x08000000),
                (0xb1020006, 0x00020604), (0xb8000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>II', ram, 0x1000+8*i, *command)
    groups = runtime_task_textures.f3dex1_triangles(bytes(ram))
    assert len(groups) == 1 and len(groups[0]) == 2
    assert groups[0][0] == (bytes(ram[0x2010:0x2020]), bytes(ram[0x2000:0x2010]), bytes(ram[0x2030:0x2040]))
    # Unknown segment invalidates the load instead of borrowing old cache contents.
    struct.pack_into('>I', ram, 0x100c, 0x09000000)
    assert runtime_task_textures.f3dex1_triangles(bytes(ram)) == []


def test_f3dex1_matrix_change_invalidates_cache_and_bad_indices_are_ignored():
    ram = f3dex1_fixture()
    commands = [(0xbc002006, 0x2000), (0x0400103f, 0x08000000),
                (0xb1020006, 0x00020604), (0x01000000, 0),
                (0xb1020006, 0x00020604), (0xb8000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>II', ram, 0x1000+8*i, *command)
    groups = runtime_task_textures.f3dex1_triangles(bytes(ram))
    assert len(groups) == 1 and len(groups[0]) == 2
    struct.pack_into('>II', ram, 0x1010, 0xb1030006, 0x00020605)  # odd cache indices
    assert not runtime_task_textures.f3dex1_triangles(bytes(ram))


def test_f3dex1_triangle_commands_respect_nonzero_cache_slot():
    ram = bytearray(0x1000)
    for i in range(4):
        ram[0x400+i*16:0x410+i*16] = bytes([i+1])*16
    commands = [(0x0408103f, 0x80000400),  # four vertices starting at cache slot four
                (0xb1080a0c, 0x00080c0e),  # two triangles
                (0xbf000000, 0x00080a0c),  # one triangle
                (0xb5000000, 0x080a0c0e)]  # quad, two triangles
    trace = b''.join(struct.pack('>II', *command) for command in commands)
    groups = runtime_task_textures._f3dex1_trace_faces(bytes(ram), trace, lambda: None)
    assert len(groups) == 1 and len(groups[0]) == 5
    assert groups[0][0] == (bytes([1])*16, bytes([2])*16, bytes([3])*16)
    assert groups[0][-1] == (bytes([1])*16, bytes([3])*16, bytes([4])*16)


def test_f3dex1_batches_reach_shared_runtime_geometry_observations():
    from decompassets.n64 import runtime_rnc_chunk_models

    ram = f3dex1_fixture()
    commands = [(0xbc002006, 0x2000), (0x0400103f, 0x08000000),
                (0xb1020006, 0x00020604), (0xb8000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>II', ram, 0x1000+8*i, *command)
    target = runtime_task_textures.f3dex1_triangles(bytes(ram))[0]
    assert target in runtime_rnc_chunk_models.observations([bytes(ram)])


def test_known_f3dex1_task_is_not_interpreted_as_f3dex2(monkeypatch):
    from decompassets.n64 import runtime_generated_lz_models, runtime_rnc_chunk_models

    ram = f3dex1_fixture()
    commands = [(0xbc002006, 0x2000), (0x0400103f, 0x08000000),
                (0xb1020006, 0x00020604), (0xb8000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>II', ram, 0x1000+8*i, *command)
    calls = []
    monkeypatch.setattr(runtime_generated_lz_models, '_batches', lambda *args: calls.append(True) or [])
    groups = runtime_rnc_chunk_models.observations([bytes(ram)])
    assert groups == runtime_task_textures.f3dex1_triangles(bytes(ram))
    assert not calls


def test_texture_rectangle_draws_even_when_mesh_textures_are_disabled():
    ram = fixture()
    # RDP texture rectangles use their own tile; gSPTexture only gates mesh draws.
    struct.pack_into('>II', ram, 0x1078, 0xe4000000, 0)
    drawn = runtime_task_textures.observations([bytes(ram)], draws_only=True)
    assert len(drawn) == 1 and drawn[0][2]['fmt'] == 'ci4'
    struct.pack_into('>II', ram, 0x1078, 0x05000204, 0)
    assert not runtime_task_textures.observations([bytes(ram)], draws_only=True)
