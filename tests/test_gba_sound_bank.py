import struct

import pytest

from decompassets import gba
from decompassets.gba import sound_bank


def bank(*, effect_instrument=1, song_gap=0, extra_length=0, loop=4, rate=13379):
    """Two instruments, one effect, two songs and two samples, laid out as the driver reads them."""
    instruments = struct.pack('<2I', 0x28, 0x3c) + bytes(20 + 20)
    effects = struct.pack('<IH6B', 1, effect_instrument, 10, 255, 255, 127, 64, 60)
    header_end = 0x20 + len(instruments)
    songs_at = header_end + len(effects)
    first_song = songs_at + 12 + song_gap
    songs = struct.pack('<3I', 2, first_song, first_song+16) + bytes(song_gap) + bytes([0x30])*32
    samples_at = songs_at + len(songs)
    one = samples_at + 8
    sounds = struct.pack('<4I', 30 + extra_length, loop, 60 << 16 | rate, 0) + bytes([0x80, 0x7f])*15 + bytes(2)
    two = one + len(sounds)
    sounds += struct.pack('<4I', 16, 0xFFFFFFFF, 60 << 16 | rate, 0) + bytes([1, 255])*8
    header = struct.pack('<8I', 0x20, header_end, header_end, header_end, 0, 0, songs_at, samples_at)
    return header + instruments + effects + songs + struct.pack('<2I', one, two) + sounds


def test_a_sound_bank_is_split_into_its_parts():
    image = bytes(64) + bank() + bytes(64)
    found = [r for r in gba.regions(image) if r['layout'].startswith('gba-sound-bank')]
    layouts = [r['layout'] for r in found]
    assert layouts.count(sound_bank.SAMPLE) == 2 and layouts.count(sound_bank.SONG) == 2
    assert {sound_bank.HEADER, sound_bank.INSTRUMENTS, sound_bank.EFFECTS,
            sound_bank.SONG_TABLE, sound_bank.SAMPLE_TABLE} <= set(layouts)
    # Every byte of the bank is named once; only the samples' alignment is left between them.
    spans = sorted((r['offset'], r['offset']+r['size']) for r in found)
    assert spans[0][0] == 64 and spans[-1][1] == 64 + len(bank())
    assert all(0 <= b[0]-a[1] < 4 for a, b in zip(spans, spans[1:]))
    sample = next(r for r in found if r['layout'] == sound_bank.SAMPLE)
    assert sample['samples'][0]['rate'] == 13379 and sample['samples'][0]['samples'] == 30
    assert 'loops from sample 4' in sample['label']
    assert gba.preview(image, sample, {})['details']['note']


@pytest.mark.parametrize('wrong', [dict(effect_instrument=2), dict(song_gap=4), dict(extra_length=4),
                                   dict(loop=30), dict(rate=12)])
def test_a_block_that_does_not_add_up_is_not_a_sound_bank(wrong):
    assert sound_bank.regions(bytes(64) + bank(**wrong) + bytes(64)) == []


def test_a_cut_off_bank_is_refused():
    whole = bank()
    for length in range(0, len(whole)-16, 8):
        assert sound_bank.regions(whole[:length]) == []
