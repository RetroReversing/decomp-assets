"""Decoded pixels must match the complete observed texture."""

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_lz30_textures as detector


def literal_stream(data):
    encoded = bytearray(len(data).to_bytes(3, 'little') + b'\0')
    for at in range(0, len(data), 30):
        encoded.extend(bytes(4))
        encoded.extend(data[at:at+30])
    return bytes(encoded)


def test_complete_pixels_and_captured_palette_preview(monkeypatch):
    pixels = bytes(range(256))*8
    palette = bytes(range(32))
    image = bytes(64) + literal_stream(pixels) + bytes(8)
    end = len(image)-8
    item = dict(fmt='ci4', swapped=False, width=64, height=64, palette_format='rgba5551-be')
    observations = [(pixels, palette, item)]
    monkeypatch.setattr(detector.runtime_task_textures, 'observations', lambda *args, **kwargs: observations)
    monkeypatch.setattr(detector.lz30, 'descriptors', lambda *args, **kwargs: [(64, end)])
    assets = detector.regions(image, [b'snapshot'])
    assert len(assets) == 1 and len(assets[0]['textures']) == 1
    entry = assets[0]['textures'][0]
    assert entry['preview_settings']['format'] == 'ci4' and entry['frames'] == entry['palettes'] == 1
    preview = n64.preview(image, assets[0], {})
    assert preview['media'] == 'image' and preview['details']['width'] == 64
    assert 'captured from RAM' in preview['details']['note']
    changed = bytearray(image)
    changed[80] ^= 1
    with pytest.raises(AssetError):
        detector.preview(bytes(changed), assets[0], {})
    observations[:] = [(pixels[:-1]+bytes((pixels[-1] ^ 1,)), palette, item)]
    assert not detector.regions(image, [b'snapshot'])


def test_missing_or_invalid_palette_is_not_promoted(monkeypatch):
    pixels = bytes(range(256))*8
    item = dict(fmt='ci4', swapped=False, width=64, height=64, palette_format='rgba5551-be')
    monkeypatch.setattr(detector.runtime_task_textures, 'observations', lambda *args, **kwargs:
                        [(pixels, None, item), (pixels, b'bad', item)])
    assert not detector.regions(b'', [b'snapshot'])
