import struct

import pytest

from decompassets.n64 import audio, compact_midi, uv_sequences


def _sequence(track):
    return struct.pack('>17I', 68, *([0]*15), 48)+track


def test_compact_midi_running_status_and_shared_phrase():
    # Restate the first event from the physical bytes behind the marker.
    track = bytes.fromhex('00 90 3c 60 18 18 40 50 18 fe 00 09 05 00 ff 2f')
    division, events = compact_midi.sequence(_sequence(track))
    assert division == 48
    assert [(event.tick, event.data, event.duration) for event in events] == [
        (0, (60, 96), 24), (24, (64, 80), 24), (24, (60, 96), 24)]
    assert compact_midi.sequence(_sequence(track.replace(b'\xfe\x00\x09', b'\xfe\x00\x02'))) is None


def test_uv_music_directory_checks_sequence_bounds():
    content = _sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f'))
    bank = b'S1'+struct.pack('>HII', 1, 12, len(content))+content
    form = b'UVMSSEQS'+struct.pack('>I', len(bank))+bank
    image = b'FORM'+struct.pack('>I', len(form))+form
    (_, _, rows), = uv_sequences.directories(image)
    assert rows[0]['notes'] == 1 and rows[0]['division'] == 48
    assert not list(uv_sequences.directories(image[:-1]))


def test_voice_selection_uses_channel_controllers_and_bank_keymap():
    sample = {'relative_offset': 0}
    voice = dict(sample=sample, key_range=(60, 65), velocity_range=(20, 127),
                 key_base=60, detune=0, volume=1, pan=64)
    note = compact_midi.Event(1, 0x92, (62, 127), 10)
    events = [compact_midi.Event(0, 0xc2, (4,)), compact_midi.Event(0, 0xb2, (10, 0)),
              compact_midi.Event(0, 0xb2, (7, 64)), note, compact_midi.Event(2, 0x92, (59, 127), 10)]
    matched, missing = uv_sequences.note_voices(events, {(0, 4): [voice]})
    assert matched == (note, dict(sample=sample, pitch=2, gain=64/127, pan=0))
    assert missing[1] is None


def test_invalid_program_keeps_the_previous_libaudio_instrument():
    sample = {'relative_offset': 0}
    voice = dict(sample=sample, key_range=(0, 127), velocity_range=(0, 127),
                 key_base=60, detune=0, volume=1, pan=64)
    events = [compact_midi.Event(0, 0xc2, (4,)), compact_midi.Event(1, 0xc2, (60,)),
              compact_midi.Event(2, 0x92, (62, 127), 10)]
    programs = {(0, 4): [voice]}
    resolved, = uv_sequences.note_voices(events, programs, instrument_count=33)
    assert resolved[1]['sample'] is sample
    unresolved, = uv_sequences.note_voices(events, programs)
    assert unresolved[1] is None
    # A valid but empty slot must not silently reuse the previous instrument.
    unresolved, = uv_sequences.note_voices(events, programs, instrument_count=61)
    assert unresolved[1] is None


@pytest.mark.parametrize('sequence_first', [False, True])
def test_music_form_uses_adjacent_named_bank_for_stereo_preview(sequence_first):
    import base64
    import io
    import wave

    from .test_native_audio import fixture

    def chunk(tag, data):
        return tag+struct.pack('>I', len(data))+data

    image, _, base = fixture(raw=True)
    bank = chunk(b'FORM', b'UVMB'+chunk(b'PAD ', bytes(8))+
                 chunk(b'.CTL', image[128:base])+chunk(b'.TBL', image[base:]))
    song = _sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f'))
    sequence = chunk(b'FORM', b'UVMS'+chunk(b'SEQS', b'S1'+struct.pack('>HII', 1, 12, len(song))+song))
    rom = b"\0\0"+sequence+bank if sequence_first else bank+sequence
    assert audio.regions(rom)[0]['table_confidence'] == 'validated'
    asset, = uv_sequences.regions(rom)
    assert asset['samples'][0]['preview_available']
    result = uv_sequences.preview(rom, asset, {'sample': 0})
    with wave.open(io.BytesIO(base64.b64decode(result['data_url'].split(',')[1]))) as output:
        assert output.getnchannels() == 2
        assert output.getframerate() == 22050
        assert any(output.readframes(output.getnframes()))
    assert result['details']['mixed_notes'] == 1
    assert result['details']['skipped_notes'] == 0


@pytest.mark.parametrize('padding', [2, 6])
def test_standalone_music_directory_follows_sample_extent(padding):
    from decompassets.n64 import audio

    from .test_native_audio import fixture

    image, _, base = fixture()
    song = _sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f'))
    sequence = b'S1'+struct.pack('>HII', 1, 12, len(song))+song
    # Trim unused fixture tail to the sample's exact extent, then align.
    rom = image[:base+58]+bytes(padding)+sequence
    asset, = uv_sequences.regions(rom, sound_banks=audio.regions(rom))
    assert asset['table_offset'] == base
    assert uv_sequences.preview(rom, asset, {'sample': 0})['details']['mixed_notes'] == 1
    shifted = image[:base+58]+bytes(10)+sequence
    assert not uv_sequences.regions(shifted, sound_banks=audio.regions(shifted))
    damaged = image[:base+58]+b'\x01'+bytes(padding - 1)+sequence
    assert not uv_sequences.regions(damaged, sound_banks=audio.regions(damaged))


def test_detached_music_directory_uses_the_complete_instrument_map():
    from .test_native_audio import fixture

    song = _sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f'))
    other_program = _sequence(bytes.fromhex('00 c0 7f 00 90 3c 60 18 00 ff 2f'))
    image, _, base = fixture()
    table_end = (base+58+15)&~15
    clip = image[:base+58]+bytes(table_end-base-58)
    index = 24

    def rom_with(songs):
        rows = [(sum(map(len, songs[:i])), len(content)) for i, content in enumerate(songs)]
        directory = b''.join(struct.pack('>II', *row) for row in rows)
        return clip[:index]+directory+clip[index+len(directory):]+b''.join(songs)

    rom = rom_with([song, song, song])
    bank = dict(audio.regions(rom)[0], table_confidence='validated')
    asset, = uv_sequences.regions(rom, sound_banks=[bank])
    assert asset['detached_index'] == index
    assert len(asset['sequences']) == 3
    result = uv_sequences.preview(rom, asset, {'sample': 0})
    assert result['details']['mixed_notes'] == 1
    assert not uv_sequences.regions(rom[:-1], sound_banks=[bank])

    unmapped = rom_with([song, other_program, song])
    asset, = uv_sequences.regions(unmapped, sound_banks=[bank])
    assert asset['media'] == 'metadata'
    assert 'control' not in asset


def test_later_preview_keeps_a_held_note_and_its_sample_loop_phase(monkeypatch):
    from decompassets.n64 import compact_midi_render

    monkeypatch.setattr(compact_midi_render, 'RATE', 100)
    note = compact_midi.Event(0, 0x90, (60, 100), 300)
    sample = dict(relative_offset=0, size=16, samples=8, codec='PCM', rate=100,
                  loop={'start': 2, 'end': 7, 'count': 100})
    voice = dict(sample=sample, pitch=0, gain=0.5, pan=0)
    image = struct.pack('>8h', 100, 1000, 2000, 3000, 4000, 5000, 6000, 7000)
    monkeypatch.setattr(compact_midi_render, '_FRAME_LIMIT', 300)
    complete, _ = compact_midi_render.render(image, 0, 50, [], [(note, voice)])
    monkeypatch.setattr(compact_midi_render, '_FRAME_LIMIT', 100)
    later, details = compact_midi_render.render(image, 0, 50, [], [(note, voice)], start_seconds=1)
    # The first 36 frames are away from either window's end fade.
    assert later[:36*4] == complete[100*4:136*4]
    assert details['start_seconds'] == 1 and details['truncated']


def test_music_window_rejects_unbounded_start():
    from decompassets import formats
    from decompassets.n64 import compact_midi_render

    with pytest.raises(formats.AssetError, match='Preview start'):
        compact_midi_render.render(b'', 0, 48, [], [], start_seconds=3601)
