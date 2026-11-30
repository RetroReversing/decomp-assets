import hashlib
import struct

import pytest

from decompassets import formats, rnc
from decompassets.n64 import runtime_rnc_music as music


def blocks(children):
    header = (4*(len(children)+2)+7)&~7
    offsets = [header]
    for child in children:
        offsets.append(offsets[-1]+len(child))
    return struct.pack(f'>{len(offsets)+1}I', len(children), *offsets).ljust(header, b'\0') + b''.join(children)


def sequence(key):
    return (struct.pack('>17I', 68, *([0]*15), 48)
            + bytes((0, 0x90, key, 96, 24, 0, 0xff, 0x2f)) + bytes(4))


def test_score_directory_requires_all_complete_sequences():
    data = blocks([bytes(8), blocks([sequence(60), sequence(62)])])
    rows = music.score_rows(data)
    assert len(rows) == 2 and [row['notes'] for row in rows] == [1, 1]
    assert music.score_rows(data[:-1]) is None
    damaged = bytearray(data)
    damaged[rows[1]['offset']] = 1
    assert music.score_rows(bytes(damaged)) is None


def test_queue_requires_linked_bank_and_sequence_events():
    ram = bytearray(1024)
    struct.pack_into('>I', ram, 0xe0, 0x80000100)
    struct.pack_into('>IIIII', ram, 0x100, 0x80000120, 0x800000e0, 0, 14 << 16, 0x80000200)
    struct.pack_into('>IIIII', ram, 0x120, 0x80000140, 0x80000100, 0, 13 << 16, 0x80000180)
    struct.pack_into('>I', ram, 0x180, 0x80000300)
    assert music.queue_link(ram, {0x80000300}, 0x200)
    assert not music.queue_link(ram, {0x80000304}, 0x200)
    struct.pack_into('>I', ram, 0x124, 0x800000e0)
    assert not music.queue_link(ram, {0x80000300}, 0x200)


def test_bank_capture_requires_every_sample_to_share_a_cartridge_base():
    controls = bytearray(1400)
    struct.pack_into('>I', controls, 4, 1280)
    controls[1024:1088] = bytes(range(64))
    samples = [dict(relative_offset=0x100*i, size=0x80+i) for i in range(8)]
    for i, sample in enumerate(samples):
        struct.pack_into('>II', controls, 32+i*16, sample['relative_offset'], sample['size'])
    ram = bytearray(4096)
    ram[256:256+len(controls)] = controls
    for i, sample in enumerate(samples):
        struct.pack_into('>I', ram, 256+32+i*16, 0xb0010000+sample['relative_offset'])
    assert music._bank_capture(ram, bytes(controls), dict(samples=samples)) == [(1536, 0x10000)]
    struct.pack_into('>I', ram, 256+32+7*16, 0xb0020700)
    assert not music._bank_capture(ram, bytes(controls), dict(samples=samples))


def test_music_preview_rechecks_all_resource_digests(monkeypatch):
    from decompassets.n64 import audio, compact_midi_render

    data = blocks([bytes(8), blocks([sequence(60), sequence(62)])])
    controls = b'B1'+bytes(64)
    image = bytes(range(128))
    digest = lambda value: hashlib.sha256(value).hexdigest()
    asset = dict(offset=1, size=19, digest=digest(data), control=2, control_size=20,
                 control_digest=digest(controls), table_offset=32, table_size=32,
                 table_digest=digest(image[32:64]), sequences=music.score_rows(data),
                 preview_settings=dict(source='rom', format='auto', offset=1))
    monkeypatch.setattr(rnc, 'unpack_at', lambda _image, at, **_kwargs:
                        (data, 19) if at == 1 else (controls, 20))
    monkeypatch.setattr(audio, 'bank', lambda *_args, **_kwargs: dict(programs={}, instrument_counts={0: 1}))
    monkeypatch.setattr(compact_midi_render, 'render', lambda *_args, **_kwargs:
                        (bytes(16), dict(mixed_notes=0, skipped_notes=1, truncated=False)))
    result = music.preview(image, asset, {'sample': 1})
    assert result['details']['sample'] == 1 and result['mime'] == 'audio/wav'
    changed = bytearray(image)
    changed[32] ^= 1
    with pytest.raises(formats.AssetError):
        music.preview(bytes(changed), asset, {'sample': 1})
    asset['control_digest'] = digest(b'changed')
    with pytest.raises(formats.AssetError):
        music.preview(image, asset, {'sample': 1})


def test_active_player_links_relocated_bank_and_live_tracks():
    controls = bytearray(256)
    struct.pack_into('>I', controls, 4, 128)
    struct.pack_into('>HHIIIII', controls, 128, 3, 0, 44100, 0, 32, 48, 64)
    ram = bytearray(2048)
    ram[256:512] = controls
    struct.pack_into('>H', ram, 256+128+2, 0x100)
    struct.pack_into('>III', ram, 256+128+12, 0x80000120, 0x80000130, 0x80000140)
    struct.pack_into('>I', ram, 600, 0x80000180)
    struct.pack_into('>I', ram, 612, 0x80000300)
    struct.pack_into('>II', ram, 636, 0x80000320, 0x80000340)
    ranges = [(0x80000300, 0x80000400)]
    assert music.player_link(ram, ranges, controls)
    struct.pack_into('>I', ram, 636, 0x80000500)
    assert not music.player_link(ram, ranges, controls)
    struct.pack_into('>I', ram, 636, 0x80000320)
    struct.pack_into('>I', ram, 256+128+16, 0x80000134)
    assert not music.player_link(ram, ranges, controls)


def test_chunked_score_checks_page_count_and_extent(monkeypatch):
    raw = blocks([bytes(8), blocks([sequence(60), sequence(62)])])
    image = bytearray(64)
    image[:4] = b'RNC\x81'
    struct.pack_into('>IIH', image, 4, len(raw), 20, 1)
    monkeypatch.setattr(rnc, 'chunked', lambda *_args, **_kwargs: dict(end=30))
    monkeypatch.setattr(rnc, 'unpack_chunked', lambda *_args, **_kwargs: raw)
    assert music._chunked_score(bytes(image), 0) == (raw, 30)
    struct.pack_into('>H', image, 12, 2)
    assert music._chunked_score(bytes(image), 0) is None
    struct.pack_into('>H', image, 12, 1)
    struct.pack_into('>I', image, 8, 100)
    assert music._chunked_score(bytes(image), 0) is None


def test_chunked_music_preview_checks_all_sources(monkeypatch):
    from decompassets.n64 import audio, compact_midi_render, rnc_b1_audio

    data = blocks([bytes(8), blocks([sequence(60), sequence(62)])])
    controls = b'B1'+bytes(64)
    image = bytes(range(128))
    digest = lambda value: hashlib.sha256(value).hexdigest()
    asset = dict(chunked=True, offset=1, size=19, digest=digest(data), control=2, control_size=20,
                 control_digest=digest(controls), table_offset=32, table_size=32,
                 table_digest=digest(image[32:64]), sequences=music.score_rows(data),
                 preview_settings=dict(source='rom', format='auto', offset=1))
    monkeypatch.setattr(music, '_chunked_score', lambda *_args, **_kwargs: (data, 19))
    monkeypatch.setattr(rnc_b1_audio, '_read', lambda *_args: (controls, 20, []))
    monkeypatch.setattr(audio, 'bank', lambda *_args, **_kwargs: dict(programs={}, instrument_counts={0: 1}))
    monkeypatch.setattr(compact_midi_render, 'render', lambda *_args, **_kwargs:
                        (bytes(16), dict(mixed_notes=0, skipped_notes=1, truncated=False)))
    assert music.preview(image, asset, {'sample': 1})['details']['sample'] == 1
    asset['digest'] = digest(b'damaged page')
    with pytest.raises(formats.AssetError):
        music.preview(image, asset, {'sample': 1})


def test_standard_score_can_preview_output_checked_controls(monkeypatch):
    from decompassets.n64 import audio, compact_midi_render, rnc_b1_audio

    data = blocks([bytes(8), blocks([sequence(60), sequence(62)])])
    controls = b'B1'+bytes(64)
    image = bytes(range(128))
    digest = lambda value: hashlib.sha256(value).hexdigest()
    asset = dict(offset=1, size=19, digest=digest(data), control=2, control_size=20,
                 control_digest=digest(controls), table_offset=32, table_size=32,
                 table_digest=digest(image[32:64]), sequences=music.score_rows(data),
                 preview_settings=dict(source='rom', format='auto', offset=1))
    def unpack(_image, at, **_kwargs):
        if at == 2:
            raise rnc.RncError('packed checksum differs')
        return data, 19
    monkeypatch.setattr(rnc, 'unpack_at', unpack)
    monkeypatch.setattr(rnc_b1_audio, '_read', lambda *_args: (controls, 20, []))
    monkeypatch.setattr(audio, 'bank', lambda *_args, **_kwargs: dict(programs={}, instrument_counts={0: 1}))
    monkeypatch.setattr(compact_midi_render, 'render', lambda *_args, **_kwargs:
                        (bytes(16), dict(mixed_notes=0, skipped_notes=1, truncated=False)))
    assert music.preview(image, asset, {'sample': 1})['details']['sample'] == 1
    asset['control_digest'] = digest(b'different controls')
    with pytest.raises(formats.AssetError):
        music.preview(image, asset, {'sample': 1})
