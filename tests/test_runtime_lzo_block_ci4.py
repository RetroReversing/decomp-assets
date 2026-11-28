"""Observed loads must match both converted pixels and their adjacent palette."""
import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_lzo_block_ci4 as packed


def fixture():
    pixels = bytes((index*17+3)%256 for index in range(128))
    rgba = bytes((index*31+9)%256 for index in range(64))
    decoded = bytearray(36)+pixels+rgba
    decoded[:6] = b'BLOCK\0'
    struct.pack_into('>I',decoded,32,len(decoded))
    # One literal run and the standard LZO1X end marker.
    compressed = bytes([17+len(decoded)])+decoded+b'\x11\0\0'
    image = bytes(32)+compressed+bytes(32)
    ram = bytearray(4096)
    ram[0x100:0x120] = packed._palette(rgba)
    ram[0x200:0x280] = pixels.translate(packed._SWAP)
    commands = [(0xfd500000,0x80000200),(0xf5500000,0x07000000),(0xe6000000,0),
                (0xf3000000,0x0703f000),(0xe7000000,0),(0xf5400400,0),
                (0xf2000000,0x0007c01c),(0xfd100000,0x80000100),(0xe8000000,0),
                (0xf5000100,0x07000000),(0xe6000000,0),(0xf0000000,0x0703c000),
                (0xe7000000,0)]
    for index, words in enumerate(commands):
        struct.pack_into('>II',ram,0x400+index*8,*words)
    return image,bytes(ram)


def test_captured_converted_pixels_and_palette_preview_through_connector():
    image, ram = fixture()
    asset, = packed.regions(image,[ram])
    item, = asset['textures']
    assert (item['pixel_offset'],item['palette_offset'],item['width'],item['height']) == (36,164,32,8)
    assert item['preview_settings']['format'] == 'ci4' and item['frames'] == item['palettes'] == 1
    assert asset['preview_settings']['display_format'] == 'CI4'
    result = n64.preview(image,asset,{})
    assert result['media'] == 'image' and result['details']['format'] == 'ci4'
    assert result['data_url'].startswith('data:image/png;base64,')
    assert 'loaded copy is not established' in asset['reason']
    asset['textures'].append(dict(item))
    assert n64.preview(image,asset,{'texture':1})['data_url'] == result['data_url']


def test_changed_pixels_or_palette_and_incomplete_resource_are_rejected():
    image, ram = fixture()
    for offset in (0x100,0x200):
        changed = bytearray(ram)
        changed[offset] ^= 0x40
        assert not packed.regions(image,[changed])
    asset, = packed.regions(image,[ram])
    with pytest.raises(AssetError):
        packed.preview(image[:asset['offset']+20],asset,{})
    with pytest.raises(AssetError):
        packed.preview(image,asset,{'texture':1})


def test_palette_conversion_uses_the_observed_alpha_threshold():
    rgba = bytes([255,128,0,16,255,128,0,17])+bytes(56)
    result = packed._palette(rgba)
    assert int.from_bytes(result[:2],'big') == 0xfc00
    assert int.from_bytes(result[2:4],'big') == 0xfc01


def test_scan_cancellation():
    image, ram = fixture()
    def stop():
        raise RuntimeError('Stopped')
    with pytest.raises(RuntimeError,match='Stopped'):
        packed.regions(image,[ram],check=stop)
