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
