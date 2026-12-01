"""Segmented rectangle tiles must match the pixels and palette of a bounded member."""
import struct
import zlib

from decompassets import n64
from decompassets.n64 import runtime_burp_textures

from .test_runtime_task_textures import fixture


def archived(data):
    encoder = zlib.compressobj(wbits=-15)
    packed = encoder.compress(data) + encoder.flush()
    start = 48
    end = (start + len(packed) + 3) & ~3
    image = bytearray(end)
    image[:8] = b'Burp' + struct.pack('>I', 2)
    struct.pack_into('>5I', image, 8, len(data), len(packed), 0, start, 0x04000000)
    struct.pack_into('>5I', image, 28, 0, 0, 0, end, 0)
    image[start:start+len(packed)] = packed
    return bytes(image)


def test_rectangle_texture_requires_complete_unique_pixels_and_palette():
    ram = fixture()
    palette = bytes(reversed(range(32)))
    ram[0x3000:0x3020] = palette
    struct.pack_into('>II', ram, 0x1078, 0xe4000000, 0)  # Texture rectangle; gSPTexture is disabled.
    pixels = bytes(ram[0x2000:0x2800])
    image = archived(palette + bytes(16) + pixels)
    asset, = runtime_burp_textures.regions(image, [bytes(ram)])
    assert asset['layout'] == 'runtime-deflate-textures'
    assert n64.preview(image, asset, {})['mime'] == 'image/png'
    assert not runtime_burp_textures.regions(archived(bytes(32) + bytes(16) + pixels), [bytes(ram)])
    assert not runtime_burp_textures.regions(archived(palette + pixels + pixels), [bytes(ram)])
    ram[0x2020] ^= 1
    assert not runtime_burp_textures.regions(image, [bytes(ram)])
