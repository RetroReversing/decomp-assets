"""Only whole task-covered CI8 images with matching compressed pixels are shown."""
import struct
import zlib

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_deflate_ci8 as textures


def fixture():
    pixels = bytes((i*37+i//11) % 256 for i in range(16*16))
    compressor = zlib.compressobj(wbits=-15)
    packed = b'\x12' + len(pixels).to_bytes(3, 'big') + compressor.compress(pixels) + compressor.flush()
    image = bytearray(0x1000)
    image[0x400:0x400+len(packed)] = packed
    ram = bytearray(0x2000)
    ram[0x800:0x900] = pixels
    ram[0x1000:0x1200] = bytes((i*19+1) % 256 for i in range(512))
    commands = [(0xfd100000, 0x1000), (0xe8000000, 0), (0xf5000100, 0x07000000),
                (0xe6000000, 0), (0xf0000000, 0x073fc000), (0xe7000000, 0)]
    for y in (0, 8):
        commands += [(0xfd48000f, 0x800), (0xf5480400, 0x07000000), (0xe6000000, 0),
                     (0xf4000000 | y*4, 0x07000000 | (16*4 << 12) | ((y+8)*4)),
                     (0xe7000000, 0), (0xf5480400, 0), (0xf2000000, 0), (0xe4000000, 0)]
    commands.append((0xb8000000, 0))
    for i, command in enumerate(commands):
        struct.pack_into('>2I', ram, 0x100+i*8, *command)
    task = bytearray(64)
    struct.pack_into('>I', task, 0, 1)
    struct.pack_into('>2I', task, 48, 0x100, len(commands)*8)
    return image, ram, task


def test_complete_tiled_image_and_captured_palette_preview():
    image, ram, task = fixture()
    asset, = textures.regions(image, [(ram, task)])
    assert (asset['textures'][0]['width'], asset['textures'][0]['height']) == (16, 16)
    assert n64.preview(image, asset, {})['media'] == 'image'
    image[asset['offset']+6] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(image, asset, {})


def test_rejects_incomplete_pixels_and_missing_tile():
    image, ram, task = fixture()
    ram[0x8f0] ^= 1
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    # Hide the first load, leaving a gap at the top of the rectangle.
    struct.pack_into('>I', ram, 0x100+6*8, 0)
    assert not textures.regions(image, [(ram, task)])


def test_rejects_ambiguous_resource_and_bad_palette():
    image, ram, task = fixture()
    image[0x800:0xb00] = image[0x400:0x700]
    assert not textures.regions(image, [(ram, task)])
    image, ram, task = fixture()
    ram[0x1000:0x1200] = bytes(512)
    assert not textures.regions(image, [(ram, task)])
