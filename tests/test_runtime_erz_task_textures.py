"""Task-reached packed textures must match both captured pixels and palette."""
import struct

from decompassets import n64
from decompassets.n64 import runtime_erz_task_textures, runtime_packed_graphics

from .test_rnc import literal_block
from .test_runtime_task_textures import fixture


def test_task_drawn_swapped_indexed_texture_matches_checksum_verified_erz():
    ram = fixture()
    # A drawn texture, stored as TMEM rows (loadblock dxt zero), with its TLUT.
    struct.pack_into('>I', ram, 0x1000 + 5*8 + 4, 0x073ff000)
    struct.pack_into('>II', ram, 0x1078, 0xd7000002, 0xffffffff)
    struct.pack_into('>II', ram, 0x1080, 0x05000204, 0)
    struct.pack_into('>II', ram, 0x1088, 0xdf000000, 0)
    pixels, palette = bytes(ram[0x2000:0x2800]), bytes(ram[0x3000:0x3020])
    stream = b'ERZ' + literal_block(pixels + palette)[3:]
    image = bytes(0x102) + stream
    captures = runtime_erz_task_textures.observations([bytes(ram)])
    assert captures and captures[0][5] is True
    assets = runtime_packed_graphics.regions(image, [bytes(ram)])
    asset = next(a for a in assets if a.get('layout') == 'runtime-erz-textures')
    assert asset['textures'][0]['swapped']
    assert n64.preview(image, asset, {})['mime'] == 'image/png'
    ram[0x2010] ^= 1
    assert not runtime_packed_graphics.regions(image, [bytes(ram)])
    damaged = bytearray(image)
    damaged[-1] ^= 1
    assert not runtime_packed_graphics.regions(bytes(damaged), [bytes(fixture())])


def test_task_texture_requires_full_unambiguous_pixels_and_adjacent_palette():
    pixels = bytes(range(64))
    palette = bytes(range(32))
    capture = (pixels, palette, 'ci4', 16, 8, True, 'rgba5551-be')
    assert runtime_erz_task_textures.items(pixels + palette, [capture])
    assert not runtime_erz_task_textures.items(pixels + b'gap' + palette, [capture])
    assert not runtime_erz_task_textures.items((pixels + palette)*2, [capture])
    assert not runtime_erz_task_textures.items(pixels[:-1] + b'\0' + palette, [capture])
