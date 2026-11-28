"""Submitted tasks must prove complete textures and their captured palettes."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_lzw_textures as textures


def fixture():
    pixels = bytes((i * 37 + i // 11) % 256 for i in range(128))
    raw = struct.pack('>I4H', 0x80800000, 16, 16, 1, 1) + pixels
    codes = [256, *raw, 257]
    bits = ''.join(f'{code:09b}' for code in codes)
    bits += '0' * (-len(bits) % 8)
    packed = len(raw).to_bytes(4, 'big') + bytes(int(bits[i:i+8], 2) for i in range(0, len(bits), 8))
    image = bytearray(0x3000)
    for i in range(8):
        start = 0x1000 + i*0x200
        struct.pack_into('>3I', image, 0x100+i*12, start, start+0x200, 1)
        image[start:start+len(packed)] = packed
    ram = bytearray(0x1000)
    ram[0x400:0x480] = bytes((v << 4 | v >> 4) & 255 for v in pixels)
    ram[0x800:0x820] = bytes((i*19+1) % 256 for i in range(32))
    commands = [(0xfd48000f, 0x400), (0xf5480400, 0x07000000), (0xe6000000, 0),
                (0xf4000000, 0x0703c03c), (0xe7000000, 0), (0xf5400400, 0),
                (0xf2000000, 0x0003c03c), (0xfd100000, 0x800), (0xe8000000, 0),
                (0xf5000100, 0x07000000), (0xe6000000, 0), (0xf0000000, 0x0703c000),
                (0xe7000000, 0), (0xe4000000, 0), (0xb8000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>2I', ram, 0x100+8*i, *command)
    task = bytearray(64)
    struct.pack_into('>I', task, 0, 1)
    struct.pack_into('>2I', task, 48, 0x100, len(commands)*8)
    return image, ram, task


def test_submitted_task_and_complete_image_produce_a_preview():
    image, ram, task = fixture()
    # Identical resources are ambiguous; use one valid compressed resource.
    for i in range(1, 8):
        image[0x1000+i*0x200:0x1004+i*0x200] = b'\0' * 4
    asset, = textures.regions(image, [(ram, task)])
    assert asset['textures'][0]['width'] == asset['textures'][0]['height'] == 16
    assert n64.preview(image, asset, {})['media'] == 'image'
    image[asset['offset']+6] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(image, asset, {})


def test_rejects_stale_task_bad_palette_and_incomplete_pixels():
    image, ram, task = fixture()
    task[0:4] = b'\0' * 4
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    ram[0x400+127] ^= 1
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    ram[0x800:0x820] = b'\0' * 32
    assert not textures.regions(image, [(ram, task)])


def test_ambiguous_resource_and_unreached_commands_are_not_reported():
    image, ram, task = fixture()
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    for i in range(1, 8):
        image[0x1000+i*0x200:0x1004+i*0x200] = b'\0' * 4
    struct.pack_into('>I', ram, 0x100, 0xb8000000)
    assert not textures.regions(image, [(ram, task)])
