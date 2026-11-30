import struct

import pytest

from decompassets import formats
from decompassets.n64 import iguana_texture_banks as banks
from decompassets.n64 import preview


def fixture():
    records = [struct.pack('>10H', 0, 0, 0, 0, 4, 3, 2, 3, 0, 0),
               struct.pack('>10H', 0, 0, 0, 0, 8, 2, 1, 2, 0, 0)]
    header = struct.pack('>I', len(records)) + b''.join(records)
    pixels = b'\x12\x10' + bytes(6) + b'\x21\x00' + bytes(6) + b'\x01\x00' + bytes(6)
    palettes = b'\xf8\x01\x07\xc1\x00\x3f' + bytes(2) + b'\xff\xff\x00\x01'
    return header, pixels, palettes


def test_layout_requires_complete_padded_streams():
    header, pixels, palettes = fixture()
    rows = banks._layout(header, pixels, palettes)
    assert len(rows) == 2
    assert (rows[1]['pixel_offset'], rows[1]['palette_offset']) == (16, 8)
    for broken in (header[:-1], header + b'\x00', header[:12] + b'\x00\x01' + header[14:]):
        assert not banks._layout(broken, pixels, palettes)
    assert not banks._layout(header, pixels[:-1], palettes)
    assert not banks._layout(header, pixels, palettes + b'\x00')


def test_preview_selects_both_formats_and_rejects_invalid_selection(monkeypatch):
    header, pixels, palettes = fixture()
    rows = banks._layout(header, pixels, palettes)
    monkeypatch.setattr(banks.iguana_archive, 'directories', lambda image: iter([{b'test.txh': (0, 1)}]))
    monkeypatch.setattr(banks, '_read', lambda *args: (rows, pixels, palettes))
    asset = dict(layout='iguana-texture-bank', bank='test', offset=0, preview_settings={})
    for index, mode in enumerate(('ci4', 'ci8')):
        result = preview(b'x', asset, {'texture': index})
        assert result['mime'] == 'image/png'
        assert result['details']['format'] == mode
    with pytest.raises(formats.AssetError):
        preview(b'x', asset, {'texture': 2})


def test_discovery_requires_all_named_members_and_bounded_chunk(monkeypatch):
    header, pixels, palettes = fixture()
    directory = {b'test.txh': (0, 1), b'test.txd': (1, 2), b'test.txc': (2, 3)}
    monkeypatch.setattr(banks.iguana_archive, 'directories', lambda image, **kwargs: iter([directory]))
    monkeypatch.setattr(banks.iguana_archive, 'unpack_program', lambda data: header)
    monkeypatch.setattr(banks.rnc, 'unpack', lambda data: palettes)
    monkeypatch.setattr(banks.rnc, 'chunked', lambda image, offset: {'end': 2, 'size': len(pixels)})
    monkeypatch.setattr(banks.rnc, 'unpack_chunked', lambda image, layout, **kwargs: pixels)
    asset, = banks.regions(b'abc')
    assert asset['bank'] == 'test'
    assert len(asset['textures']) == 2
    assert asset['textures'][0]['preview_settings'] == dict(format='ci4', width=3, height=2)
    monkeypatch.setattr(banks.rnc, 'chunked', lambda image, offset: {'end': 3, 'size': len(pixels)})
    assert banks.regions(b'abc') == []
    del directory[b'test.txc']
    assert banks.regions(b'abc') == []
