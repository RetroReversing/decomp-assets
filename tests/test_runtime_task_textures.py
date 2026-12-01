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
