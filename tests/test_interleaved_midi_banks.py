"""Synthetic B1 banks can place an S1 MIDI directory before their waves."""
import struct

from decompassets.n64 import audio

from .test_diet_audio import _midi
from .test_native_audio import fixture, wav


def image_with_banks(count=2, pad=True):
    source, _, base = fixture()
    control, samples = source[128:128+audio.bank(source, 128)['size']], source[base:]
    score = _midi(bytes.fromhex('00 90 3c 7f 30 80 3c 00 00 ff 2f 00'))
    directory = b'S1' + struct.pack('>HII', 1, 12, len(score)) + score
    data = bytearray(128)
    offsets, tables = [], []
    for _ in range(count):
        offsets.append(len(data));data.extend(control);data.extend(bytes(8));data.extend(directory)
        data.extend(bytes(-len(data) % 8) if pad else b'');tables.append(len(data));data.extend(samples)
        data.extend(bytes(-len(data) % 16))
    return bytes(data), offsets, tables


def test_repeated_valid_midi_directories_locate_their_sample_tables():
    image, offsets, tables = image_with_banks()
    found = audio.regions(image)
    for offset, table in zip(offsets, tables):
        asset = next(row for row in found if row['offset'] == offset and row['audio_kind'] == 'sample bank')
        assert asset['table_offset'] == table and asset['table_layout'] == 'interleaved-midi'
        assert any(wav(audio.preview(image, asset, {}))[1])
    # One uncorroborated record is insufficient to claim the repeating layout.
    single, _, _ = image_with_banks(1)
    assert not audio._interleaved_s1_tables(single, list(audio._candidates(single)), lambda: None)


def test_damaged_midi_or_sample_frames_do_not_pair_the_bank():
    image, offsets, tables = image_with_banks(3)
    corrupt = bytearray(image)
    corrupt[tables[0]] = 0xff  # Invalid predictor selector.
    pairs = audio._interleaved_s1_tables(bytes(corrupt), list(audio._candidates(corrupt)), lambda: None)
    assert offsets[0] not in pairs and set(pairs) == set(offsets[1:])
    corrupt = bytearray(image)
    info = audio.bank(image, offsets[0])
    corrupt[offsets[0]+info['size']+8+12] = 0  # Invalid Standard MIDI header.
    pairs = audio._interleaved_s1_tables(bytes(corrupt), list(audio._candidates(corrupt)), lambda: None)
    assert offsets[0] not in pairs and set(pairs) == set(offsets[1:])


def test_a_sample_table_can_start_right_where_its_midi_file_ends():
    image, offsets, tables = image_with_banks(pad=False)
    assert any(table % 8 for table in tables)
    pairs = audio._interleaved_s1_tables(image, list(audio._candidates(image)), lambda: None)
    assert {offset: pair[1] for offset, pair in pairs.items()} == dict(zip(offsets, tables))
