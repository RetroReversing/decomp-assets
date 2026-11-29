import hashlib
import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rnc_scl_textures as textures


def test_file_directory_requires_contiguous_bounded_members():
    raw = bytearray(64)
    struct.pack_into('>4s7I', raw, 0, b'SCL\0', 2, 16, 0, 32, 0, 48, 0)
    struct.pack_into('>4I', raw, 32, 0, 8, 8, 8)
    assert textures.files(raw) == [(48, 56), (56, 64)]
    struct.pack_into('>I', raw, 40, 9)
    assert not textures.files(raw)


def test_task_reached_texture_uses_palette_active_at_draw(monkeypatch):
    ram = bytearray(0x3000)
    pixels = bytes(range(256))*8
    palette1, palette2 = bytes(range(32)), bytes(reversed(range(32)))
    ram[0x1000:0x1800] = pixels
    ram[0x1800:0x1820] = palette1
    ram[0x1820:0x1840] = palette2
    commands = [(0xe7000000, 0), (0xdb060000, 0), (0xdb060014, 0x1000),
                (0xdb060010, 0x1800), (0xde000000, 0x200), (0xdf000000, 0)]
    struct.pack_into('>12I', ram, 0x100, *(x for pair in commands for x in pair))
    commands = [(0xfd100000, 0x04000000), (0xe8000000, 0), (0xf5000100, 0x07000000),
                (0xe6000000, 0), (0xf0000000, 0x0703c000), (0xe7000000, 0),
                (0xfd500000, 0x05000000), (0xf5500000, 0x07080200),
                (0xe6000000, 0), (0xf3000000, 0x073ff200), (0xe7000000, 0),
                (0xf5400800, 0x00080200), (0xf2000000, 0x000fc0fc),
                (0x05000204, 0), (0xdf000000, 0)]
    struct.pack_into('>30I', ram, 0x200, *(x for pair in commands for x in pair))
    monkeypatch.setattr(textures.runtime_direct_models, '_tasks', lambda _: [0x100])
    result = textures.observations(ram)
    assert len(result) == 1
    assert next(iter(result.values())) == pixels
    assert next(iter(result))[3] == palette1
    # A replaced palette must not be associated with the earlier one.
    struct.pack_into('>I', ram, 0x204, 0x04000020)
    assert next(iter(textures.observations(ram)))[3] == palette2
    # Without a draw there is no evidence this tile was used.
    struct.pack_into('>I', ram, 0x200+13*8, 0xdf000000)
    assert not textures.observations(ram)


def test_preview_checks_captured_data(monkeypatch):
    pixels, palette = bytes(range(256))*8, bytes(range(32))
    raw = pixels+palette
    monkeypatch.setattr(textures.rnc, 'chunked', lambda *_: {'size': len(raw)})
    monkeypatch.setattr(textures.rnc, 'unpack_chunked', lambda _, __, lo, hi: raw[lo:hi])
    asset = dict(stream=0, textures=[dict(pixel=0, palette_offset=len(pixels), width=64, height=64,
        digest=hashlib.sha256(raw).hexdigest())], preview_settings={}, reason='captured')
    assert textures.preview(b'', asset, {})['details']['width'] == 64
    asset['textures'][0]['digest'] = 'bad'
    with pytest.raises(formats.AssetError):
        textures.preview(b'', asset, {})


def test_regions_require_unique_pixels_and_palette_in_same_member(monkeypatch):
    pixels = bytes(range(128))
    palette = bytes(range(128, 160))
    member = palette + pixels + b'\xff' * 32
    raw = bytearray(48 + len(member))
    struct.pack_into('>4s7I', raw, 0, b'SCL\0', 1, len(member), 0, 32, 0, 48, 0)
    struct.pack_into('>2I', raw, 32, 0, len(member))
    raw[48:] = member
    layout = {'size': len(raw), 'chunks': [(100, 20)]}
    monkeypatch.setattr(textures, 'observations', lambda *_: {(16, 16, b'digest', palette): pixels})
    monkeypatch.setattr(textures.rnc, 'chunked', lambda *_: layout)
    monkeypatch.setattr(textures.rnc, 'unpack_chunked',
                        lambda _, __, lo=0, hi=None, **kwargs: raw[lo:hi])
    assert len(textures.regions(b'RNC\x81', [b'ram'])) == 1
    raw[-32:] = palette
    assert not textures.regions(b'RNC\x81', [b'ram'])
    raw[-32:] = b'\xff' * 32
    struct.pack_into('>4s7I', raw, 0, b'SCL\0', 2, len(member), 0, 32, 0, 48, 0)
    struct.pack_into('>4I', raw, 32, 0, 32, 32, len(member)-32)
    assert not textures.regions(b'RNC\x81', [b'ram'])


@pytest.mark.parametrize('case', ['adjacent', 'separated', 'duplicate_palette', 'duplicate_pixels', 'broken_directory'])
def test_unnamed_resource_requires_unique_adjacent_palette_and_pixels(monkeypatch, case):
    pixels = bytes(range(128))
    palette = bytes(range(128, 160))
    raw = bytearray(palette + pixels + b'\xff' * 256)
    if case == 'separated':
        raw = bytearray(palette + b'\xff' * 16 + pixels + b'\xff' * 256)
    elif case == 'duplicate_palette':
        raw[-32:] = palette
    elif case == 'duplicate_pixels':
        raw[-128:] = pixels
    elif case == 'broken_directory':
        raw[:4] = b'SCL\0'
    layout = {'size': len(raw), 'chunks': [(100, 20)]}
    monkeypatch.setattr(textures, 'observations', lambda *_: {(16, 16, b'digest', palette): pixels})
    monkeypatch.setattr(textures.rnc, 'chunked', lambda *_: layout)
    monkeypatch.setattr(textures.rnc, 'unpack_chunked', lambda *_, **__: bytes(raw))
    assert bool(textures.regions(b'RNC\x81', [b'ram'])) == (case == 'adjacent')
