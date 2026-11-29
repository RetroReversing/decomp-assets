"""Tiled CI4 loads must prove their rows, palette and original image bytes."""
import base64
import struct

import pytest

from decompassets import formats, n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_textures
from decompassets.n64 import runtime_tiled_textures as tiled


def fixture(*, second_top=3, virtual=False, palette_index=0):
    stride, height = 32, 8
    pixels = bytes((i*37+i//11+17) % 256 for i in range(stride*height))
    palette = bytes((i*23+i//17+7) % 256 for i in range(512))
    image = bytes(32) + palette + bytes(37) + pixels + bytes(32)
    ram = bytearray(8192)
    ram[0x200:0x200+len(pixels)] = pixels
    ram[0x600:0x800] = palette
    base = 0x80000000 if virtual else 0
    for at, top, bottom in ((0x900, 0, 3), (0x980, second_top, 7)):
        xy0 = top*4
        source_end = (15*4+2) << 12 | bottom*4
        render_end = (31*4) << 12 | bottom*4
        commands = [(0xfd48001f,base+0x200), (0xf5480400,0x07000000), (0xe6000000,0),
                    (0xf4000000 | xy0,0x07000000 | source_end), (0xe7000000,0),
                    (0xf5400400,palette_index << 20), (0xf2000000 | xy0,render_end), (0xfd100000,base+0x600),
                    (0xe8000000,0), (0xf5000100,0x07000000), (0xe6000000,0),
                    (0xf0000000,0x073fc000), (0xe7000000,0)]
        for index, pair in enumerate(commands):
            struct.pack_into('>II',ram,at+index*8,*pair)
    return image, bytes(ram)


@pytest.mark.parametrize('virtual', [False, True])
def test_ci4_preview_crops_only_the_contiguous_observed_columns(virtual):
    image, ram = fixture(virtual=virtual)
    asset, = tiled.ci4_regions(image, [ram])
    assert (asset['width'], asset['height'], asset['row_stride'], asset['row_start']) == (32, 8, 32, 0)
    result = n64.preview(image, asset, {})
    assert result['media'] == 'image' and result['details']['format'] == 'ci4'
    assert base64.b64decode(result['data_url'].split(',')[1]).startswith(b'\x89PNG\r\n\x1a\n')


def test_ci4_uses_the_observed_palette_slot_and_source_stride():
    image, ram = fixture(palette_index=7)
    asset, = tiled.ci4_regions(image, [ram])
    assert asset['palette_index'] == 7
    pixels = b''.join(ram[0x200+y*32:0x200+y*32+16] for y in range(8))
    palette = ram[0x600+7*32:0x600+8*32]
    expected = formats.preview(pixels+palette, dict(format='ci4', width=32, height=8, offset=0,
                                                     palette_offset=len(pixels), palette_format='rgba5551-be'))
    assert n64.preview(image, asset, {})['data_url'] == expected['data_url']


def test_runtime_texture_scan_includes_the_tiled_ci4_recognizer():
    image, ram = fixture()
    assets = runtime_textures.regions(image, [ram])
    assert any(asset['layout'] == tiled.CI4_LAYOUT for asset in assets)


def test_ci4_rejects_unobserved_rows_duplicate_bytes_and_changed_data():
    image, ram = fixture(second_top=5)
    first, = tiled.ci4_regions(image, [ram])
    assert first['height'] == 4  # the later tile does not establish the missing row
    assert not tiled.ci4_regions(image+image, [ram])
    image, ram = fixture()
    changed = bytearray(ram)
    changed[0x200] ^= 1
    assert not tiled.ci4_regions(image, [changed])
    asset, = tiled.ci4_regions(image, [ram])
    for offset in (asset['offset'], asset['palette_offset']):
        changed = bytearray(image)
        changed[offset] ^= 1
        with pytest.raises(AssetError, match='changed'):
            tiled.preview_ci4(bytes(changed), asset, {})


def test_ci4_rejects_mismatched_load_and_unproven_palette():
    image, ram = fixture()
    for offset in (0x904, 0x929, 0x94c):
        changed = bytearray(ram)
        changed[offset] ^= 4
        changed[offset+0x80] ^= 4
        assert not tiled.ci4_regions(image, [changed])
