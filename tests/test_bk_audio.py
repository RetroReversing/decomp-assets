"""Instrument banks expose only bounded, completely checked samples."""

import struct

import pytest

from decompassets.n64 import audio, bk_audio


def bank():
    image = bytearray(0x120)
    image[:4] = b'BK  '
    struct.pack_into('>I', image, 4, len(image))
    image[12:14] = b'CR'
    struct.pack_into('>H', image, 0x12, 0x40)
    struct.pack_into('>7IHHI', image, 0x40, 0xa0, 18, 0, 0, 0, 0, 0x80, 32, 0, 32000)
    image[0xa0:0xb2] = bytes([0x10] + [0x11]*8 + [0x10] + [0x11]*8)
    return image


def test_bounded_bank_previews_a_sample():
    image = bank()
    rows = bk_audio.regions(image)
    assert len(rows) == 1 and rows[0]['sample_count'] == 1
    preview = audio.preview(image, rows[0], {})
    assert preview['media'] == 'audio' and preview['details']['rate'] == 32000


@pytest.mark.parametrize('change', ['format', 'outside', 'book', 'predictor', 'padding', 'descriptor'])
def test_rejects_unverified_bank_data(change):
    image = bank()
    if change == 'format':image[12:14] = b'DR'
    if change == 'outside':struct.pack_into('>I', image, 0x40, len(image))
    if change == 'book':struct.pack_into('>I', image, 0x58, len(image))
    if change == 'predictor':image[0xa0] = 1
    if change == 'padding':
        struct.pack_into('>I', image, 0x44, 19)
        image[0xb2] = 1
    if change == 'descriptor':struct.pack_into('>H', image, 0x12, len(image)-16)
    assert bk_audio.regions(image) == []


def test_rejects_samples_overlapping_controls():
    image = bank()
    struct.pack_into('>I', image, 0x40, 0x80)
    assert bk_audio.regions(image) == []


def test_scan_respects_cancellation():
    image = bank()
    calls = 0

    def check():
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError('stopped')

    with pytest.raises(RuntimeError, match='stopped'):
        bk_audio.regions(image, check=check)
