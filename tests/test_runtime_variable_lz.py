"""A submitted task must prove both pixels and palette for a compressed tile."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_variable_lz as textures


def pack(data):
    return b''.join(bytes([0x80+len(data[i:i+16])-1])+data[i:i+16] for i in range(0, len(data), 16))


def fixture():
    image = bytearray(0x3000)
    table, base, pos = 0x1000, 0x400, 0x1080
    packed = b'\x83abc'
    pixels = bytes((i*37+i//11) % 256 for i in range(128))
    for index in range(8):
        raw = bytes((v+index-1) % 256 for v in pixels)
        data = packed if index == 0 else pack(raw)
        struct.pack_into('>4I', image, table+16*index, 4 if index == 0 else 10,
                         4 if index == 0 else len(raw), pos-base, index+1)
        image[pos:pos+len(data)] = data
        pos += len(data)
    ram = bytearray(0x2000)
    ram[0x800:0x880] = pixels
    ram[0x1000:0x1020] = bytes((i*19+1) % 256 for i in range(32))
    commands = [(0xfd100000, 0x1000), (0xe8000000, 0), (0xf5000100, 0x07000000),
                (0xe6000000, 0), (0xf0000000, 0x0703c000), (0xe7000000, 0),
                (0xfd500000, 0x800), (0xf5500000, 0x07000000), (0xe6000000, 0),
                (0xf3000000, 0x0703f000), (0xe7000000, 0), (0xf5400000, 0),
                (0xf2000000, 0x0003c03c), (0xde000000, 0), (0xdf000000, 0)]
    for index, command in enumerate(commands):
        struct.pack_into('>2I', ram, 0x100+8*index, *command)
    task = bytearray(64)
    struct.pack_into('>I', task, 0, 1)
    struct.pack_into('>2I', task, 48, 0x100, len(commands)*8)
    return image, ram, task


def test_task_backed_complete_texture_preview():
    image, ram, task = fixture()
    assert textures.has_resources(image)
    asset, = textures.regions(image, [(ram, task)])
    assert (asset['textures'][0]['width'], asset['textures'][0]['height']) == (16, 16)
    assert n64.preview(image, asset, {})['media'] == 'image'
    image[asset['offset']+3] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(image, asset, {})


def test_rejects_incomplete_pixels_palette_and_invalid_directory():
    image, ram, task = fixture()
    ram[0x87f] ^= 1
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    ram[0x1000:0x1020] = bytes(32)
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    image[0x1007] = 5
    assert not textures.has_resources(image)


def test_decoder_rejects_unbounded_or_truncated_input():
    assert textures.decode(b'\x83ABCD\x43', 10) == (b'ABCDABCDAB', 6)
    assert textures.decode(b'\x00', 2) is None
    assert textures.decode(b'\x84AB', 5) is None
    assert textures.decode(b'\xff'*40, 1) is None


def test_rejects_incomplete_load_and_ambiguous_resource():
    image, ram, task = fixture()
    # A smaller RDP load cannot establish the complete tile dimensions.
    struct.pack_into('>I', ram, 0x100+9*8+4, 0x0701f000)
    assert not textures.regions(image, [(ram, task)])

    image, ram, task = fixture()
    # Two occurrences provide no evidence of which cartridge bytes were used.
    pixels = bytes(ram[0x800:0x880])
    first_resource = 0x1080 + len(b'\x83abc')
    second_resource = first_resource + len(pack(pixels))
    image[second_resource:second_resource+len(pack(pixels))] = pack(pixels)
    assert not textures.regions(image, [(ram, task)])
