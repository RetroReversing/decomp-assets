import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rnc_task_ci4 as textures


def capture():
    pixels = bytes(range(32))
    palette = bytes(range(32, 64))
    item = dict(fmt='ci4', width=8, height=8, space=128, address=0x2000,
                palette_space=128, palette_address=0x2020, palette_format='rgba5551-be', swapped=False)
    return pixels, palette, item


def test_capture_accepts_relocated_palette_but_requires_complete_unswapped_pixels(monkeypatch):
    pixels, palette, item = capture()
    monkeypatch.setattr(textures.runtime_task_textures, 'observations', lambda *_args, **_kwargs: [(pixels, palette, item)])
    assert len(textures.observations([b''])) == 1
    item['palette_address'] += 1
    assert len(textures.observations([b''])) == 1
    item['palette_address'] -= 1
    item['swapped'] = True
    assert textures.observations([b'']) == []


def test_ambiguous_sources_preview_and_detect_changed_resource(monkeypatch):
    pixels, palette, _ = capture()
    monkeypatch.setattr(textures, 'observations', lambda *_args, **_kwargs: [(pixels, palette, 8, 8, 'rgba5551-be')])
    image = bytearray(128)
    for start in (0, 64):
        image[start:start+4] = b'RNC\x01'
        struct.pack_into('>II', image, start+4, 64, 1)
    monkeypatch.setattr(textures.rnc, 'unpack_at', lambda *_args, **_kwargs: (pixels+palette, 19))
    assets = textures.regions(bytes(image), [b''])
    assert len(assets) == 2 and all(len(a['textures'][0]['source_candidates']) == 2 for a in assets)
    result = textures.preview(bytes(image), assets[0], {'texture': 0})
    assert result['media'] == 'image' and result['details']['width'] == 8
    assert 'source is unknown' in result['details']['note']
    changed = bytearray(image)
    changed[10] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(changed), assets[0], {'texture': 0})


def test_incomplete_source_search_does_not_claim_uniqueness(monkeypatch):
    pixels, palette, _ = capture()
    monkeypatch.setattr(textures, 'observations', lambda *_args, **_kwargs: [(pixels, palette, 8, 8, 'rgba5551-be')])
    image = bytearray(128)
    for start in (0, 64):
        image[start:start+4] = b'RNC\x01'
        struct.pack_into('>II', image, start+4, 64, 1)
    monkeypatch.setattr(textures, '_MAX_MATCHES', 1)
    monkeypatch.setattr(textures.rnc, 'unpack_at', lambda *_args, **_kwargs: (pixels+palette, 19))
    assert textures.regions(bytes(image), [b'']) == []


def test_same_pixels_with_distinct_palette_formats_keep_distinct_settings(monkeypatch):
    pixels, palette, _ = capture()
    captures = [(pixels, palette, 8, 8, 'rgba5551-be'), (pixels, palette, 8, 8, 'ia16')]
    monkeypatch.setattr(textures, 'observations', lambda *_args, **_kwargs: captures)
    image = bytearray(64)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 64, 1)
    monkeypatch.setattr(textures.rnc, 'unpack_at', lambda *_args, **_kwargs: (pixels+palette, 19))
    asset, = textures.regions(bytes(image), [b''])
    assert [item['preview_settings']['palette_format'] for item in asset['textures']] == ['rgba5551-be', 'ia16']


def test_separate_runtime_palette_still_requires_adjacent_source_bytes(monkeypatch):
    pixels, palette, item = capture()
    item['palette_address'] = 0x3000
    monkeypatch.setattr(textures.runtime_task_textures, 'observations', lambda *_args, **_kwargs: [(pixels, palette, item)])
    image = bytearray(128)
    image[:4] = b'RNC\x01'
    struct.pack_into('>II', image, 4, 80, 1)
    monkeypatch.setattr(textures.rnc, 'unpack_at', lambda *_args, **_kwargs: (pixels+b'gap'+palette, 19))
    assert textures.regions(bytes(image), [b'']) == []
    monkeypatch.setattr(textures.rnc, 'unpack_at', lambda *_args, **_kwargs: (pixels+palette, 19))
    asset, = textures.regions(bytes(image), [b''])
    assert textures.preview(bytes(image), asset, {'texture': 0})['media'] == 'image'
