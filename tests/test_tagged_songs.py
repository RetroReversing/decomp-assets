import base64
import io
import json
import struct
import wave

import pytest

from decompassets import formats
from decompassets.n64 import tagged_archives, tagged_songs


def _literals(data):
    """`data` as literal runs only."""
    return b''.join(bytes((len(data[at:at+16])-1,))+data[at:at+16] for at in range(0, len(data), 16))


def _song(instruments, stream, *, channels=2, packed=True):
    table = b''.join(struct.pack('<IIIBBH', *item[:4], 0, item[4]) for item in instruments)
    body = len(stream).to_bytes(4, 'big')+_literals(stream) if packed else stream
    return b'DCM1'+bytes((channels, len(instruments)))+struct.pack('<II', len(body), 0)+table+body


# Instrument 0, a note at the game's 8363 Hz, then the other channel and a whole tick left empty.
_NOTE = bytes((0x7a,))+struct.pack('<H', 8363)+bytes((64, 128, 0))+b'\x80'+b'\x81'
_INSTRUMENTS = [(64, 0, 0, 2, 0), (32, 8, 32, 7, 1)]


def test_unpack_copies_from_the_ring():
    # The ring starts with 0..255, then 255..0, then each value four times; a copy names a place in it.
    assert tagged_songs.unpack(bytes((0x20, 0x05)), 4) == bytes((5, 6, 7, 8))
    assert tagged_songs.unpack(bytes((0x11, 0x00)), 3) == bytes((255, 254, 253))
    assert tagged_songs.unpack(bytes((0x12, 0x04)), 3) == bytes((1, 1, 1))
    # A literal lands at place 0, and a copy from there reads what it has just written.
    assert tagged_songs.unpack(b'\x00\xaa'+bytes((0x10, 0x00)), 4) == bytes((0xaa,))*4
    assert tagged_songs.unpack(b'\x01ab', 1) is None
    assert tagged_songs.unpack(b'\x03ab', 4) is None


def test_song_and_effect_read_alike():
    packed = tagged_songs.song(_song(_INSTRUMENTS, _NOTE))
    plain = tagged_songs.song(_song(_INSTRUMENTS, b'\x79'+_NOTE[1:]+b'', packed=False))
    assert packed.packed and not plain.packed
    assert packed.stream == _NOTE and [i.size for i in packed.instruments] == [64, 64]
    assert tagged_songs.song(b'DCM1'+bytes(20)) is None
    assert tagged_songs.song(b'NOPE'+_song(_INSTRUMENTS, _NOTE)[4:]) is None


def test_commands_and_timing():
    stream = (bytes((0x7f,))+struct.pack('<H', 11025)+bytes((64, 200, 1, 2, 0x40, 250))+b'\x80'
              + b'\x80\x80'+bytes((0x20, 0, 0x80)))
    events, milliseconds = tagged_songs.events(tagged_songs.song(_song(_INSTRUMENTS, stream)))
    first, empty_volume = events[0], events[-1]
    assert first.start and first.instrument == 1 and abs(first.pitch-11025) <= 6
    assert (first.pan, first.volume, first.sample_offset) == (200, 128, 256)
    # Tempo 250 makes a tick 10 ms, and a volume of nothing plays as one.
    assert (empty_volume.milliseconds, empty_volume.volume, milliseconds) == (20, 16, 30)
    with pytest.raises(ValueError):
        tagged_songs.events(tagged_songs.song(_song(_INSTRUMENTS, _NOTE[:4])))
    with pytest.raises(ValueError):
        tagged_songs.events(tagged_songs.song(_song(_INSTRUMENTS, bytes((0x08, 9, 0x80)))))


def test_rates():
    assert tagged_songs.hertz(0) == 0
    assert abs(tagged_songs.hertz(8363)-8363) <= 1
    # Two bits of exponent: 0x4000 starts the second range, shifted once.
    assert abs(tagged_songs.hertz(0x4000 | 100)-(0x4000+200)) <= 10
    assert tagged_songs.hertz(0xc000 | 0x3fff) <= 72000


def _member(body):
    return b'H2ON'+len(body).to_bytes(4, 'big')+body


def _archive(bodies):
    members = [_member(body) for body in bodies]
    count = len(members)+1
    offsets, position = [], 2+4*count
    for member in members:
        offsets.append(position)
        position += len(member)
    offsets.append(position)
    return struct.pack(f'>H{count}I', count, *offsets)+b''.join(members)


_SAMPLES = [bytes((at*7+n) % 256 for at in range(64)) for n in range(5)]
_BANK = [(64, 0, 0, 2, 0), (32, 8, 32, 7, 1), (64, 16, 64, 6, 2), (64, 0, 0, 2, 3)]


def _image(bank=_BANK):
    songs = [_song(bank, _NOTE), _song(bank, b'\x7b'+_NOTE[1:-2]+b'\x00\x80'+b'\x81', packed=False),
             b'other data', b'more other data', b'and more']
    first, second = _archive(songs), _archive(_SAMPLES)
    second_at = 64+(len(first)+31)//16*16
    return bytes(64)+first+bytes(second_at-64-len(first))+second+bytes(64)


def _audio(image):
    rows = tagged_archives.regions(image)
    return json.loads(json.dumps([row for row in rows if row.get('media') == 'audio']))


def _wav(result):
    return wave.open(io.BytesIO(base64.b64decode(result['data_url'].split(',')[1])))


def test_songs_and_samples_are_found_and_play():
    image = _image()
    song, effect, *samples = _audio(image)
    assert (song['kind'], effect['kind']) == ('music sequence', 'music sequence')
    assert song['label'].endswith('(song)') and effect['label'].endswith('(sound effect)')
    assert [row['bits'] for row in samples] == [8, 16, 8, 8]
    assert [row['samples'][0]['samples'] for row in samples] == [64, 32, 64, 64]
    # The notes give the first sample its rate; the others have no note.
    assert abs(samples[0]['rate']-8363) <= 1 and samples[1]['rate'] == 22050
    assert tagged_archives.preview(image, song, {})['fields']['Instruments'] == 4
    played = tagged_archives.preview(image, song, {'sample': 0})
    assert played['details']['voice_starts'] == 1 and _wav(played).getnchannels() == 2
    eight = _wav(tagged_archives.preview(image, samples[0], {}))
    assert (eight.getsampwidth(), eight.getnframes()) == (1, 64)
    assert eight.readframes(64) == bytes(value ^ 128 for value in _SAMPLES[0])
    sixteen = _wav(tagged_archives.preview(image, samples[1], {}))
    assert (sixteen.getsampwidth(), sixteen.readframes(32)) == (2, _SAMPLES[1])


def test_no_sample_archive_without_every_length():
    wrong = [(63, 0, 0, 2, 0), *_BANK[1:]]
    assert not _audio(_image(wrong))
    assert not _audio(_image(_BANK[:3]))


def test_changed_song_is_reported():
    image = _image()
    song = _audio(image)[0]
    with pytest.raises(formats.AssetError):
        tagged_archives.preview(bytes(len(image)), song, {'sample': 0})
