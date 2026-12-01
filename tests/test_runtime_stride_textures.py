"""Captured palettes, pixels and resource identity must all agree."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_stride_textures as texture


def _capture():
    ram = bytearray(0x600)
    pixels = bytes(range(64))
    ram[0x100:0x140] = pixels
    for i in range(256):
        struct.pack_into('>H', ram, 0x300+i*2, (i << 1) | 1)
    palette = [(0xef008000, 0), (0xfd100000, 0x300), (0xe8000000, 0), (0xf5000100, 0x07000000),
               (0xe6000000, 0), (0xf0000000, 0x073fc000), (0xe7000000, 0)]
    tile = [(0xfd500000, 0x100), (0xf5500000, 0x07000000), (0xe6000000, 0),
            (0xf3000000, 0x0701f000), (0xe7000000, 0), (0xf5480200, 0), (0xf2000000, 0x0001c01c)]
    return bytes(ram), palette, tile, pixels


def _pack(commands):
    return b''.join(struct.pack('>2I', *command) for command in commands)


def test_observation_requires_matching_palette_tile_and_bounds():
    ram, palette, tile, pixels = _capture()
    found = list(texture._observed(ram, _pack(palette+tile)))
    assert len(found) == 1 and found[0][0] == pixels and found[0][2:] == (8, 8, 'rgba5551-be')
    ia_palette = list(palette)
    ia_palette[0] = (0xef00c000, 0)
    assert list(texture._observed(ram, _pack(ia_palette+tile)))[0][-1] == 'ia16'
    assert not list(texture._observed(ram, _pack(palette[1:]+tile)))
    assert not list(texture._observed(ram, _pack(tile)))
    stale = palette+[(0xfd100000, 0x300), (0, 0)]+tile
    assert not list(texture._observed(ram, _pack(stale)))
    assert not list(texture._observed(ram, _pack(palette+[(0xf0000000, 0)]+tile)))
    invalid = list(tile)
    invalid[3] = (0xf3000000, 0x0700f000)
    assert not list(texture._observed(ram, _pack(palette+invalid)))
    wrong_tile = list(tile)
    wrong_tile[3] = (0xf3000000, 0x0601f000)
    assert not list(texture._observed(ram, _pack(palette+wrong_tile)))
    wrong_palette = list(palette)
    wrong_palette[5] = (0xf0000000, 0x063fc000)
    assert not list(texture._observed(ram, _pack(wrong_palette+tile)))


def test_preview_requires_unique_exact_pixels_and_unchanged_resource(monkeypatch):
    ram, palette, tile, pixels = _capture()
    source = bytes([0xbf])+pixels[:32]+bytes([0xbf])+pixels[32:]+b'\xff'
    monkeypatch.setattr(texture.stride_rle, 'resources', lambda *_args, **_kwargs: [(0, len(source), pixels)])
    assets = texture.regions(source, [(ram, _pack(palette+tile))])
    assert len(assets) == 1 and assets[0]['texture_count'] == 1
    assert n64.preview(source, assets[0], {})['data_url'].startswith('data:image/png;base64,')
    assert assets[0]['textures'][0]['preview_settings']['format'] == 'ci8'
    assert assets[0]['textures'][0]['preview_settings']['palette_format'] == 'rgba5551-be'
    with pytest.raises(formats.AssetError):
        texture.preview(bytes(len(source)), assets[0], {})
    monkeypatch.setattr(texture.stride_rle, 'resources', lambda *_args, **_kwargs: [(0, len(source), pixels*2)])
    assert texture.regions(source, [(ram, _pack(palette+tile))]) == []


def test_preview_uses_the_captured_palette_mode(monkeypatch):
    ram, palette, tile, pixels = _capture()
    palette[0] = (0xef00c000, 0)
    source = bytes([0xbf])+pixels[:32]+bytes([0xbf])+pixels[32:]+b'\xff'
    monkeypatch.setattr(texture.stride_rle, 'resources', lambda *_args, **_kwargs: [(0, len(source), pixels)])
    asset, = texture.regions(source, [(ram, _pack(palette+tile))])
    original = formats.preview
    seen = []
    def preview(data, options):
        seen.append(options['palette_format'])
        return original(data, options)
    monkeypatch.setattr(formats, 'preview', preview)
    assert n64.preview(source, asset, {})['media'] == 'image'
    assert seen == ['ia16']
    assert asset['textures'][0]['preview_settings']['palette_format'] == 'ia16'


def test_scanning_commands_checks_for_cancellation_before_any_texture():
    calls = []
    def check():
        calls.append(None)
        if len(calls) == 2:
            raise RuntimeError('cancelled')
    with pytest.raises(RuntimeError, match='cancelled'):
        texture.regions(b'', [(b'', _pack([(0, 0)] * 4104))], check=check)
