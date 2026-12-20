"""S1 sequence banks whose entries are plain Standard MIDI files."""
import struct

from decompassets import n64
from decompassets.n64 import standard_midi_banks as banks

TRACK = bytes.fromhex('00 90 3c 7f 30 80 3c 00 00 ff 2f 00')


def song(track=TRACK, understate=0, tail=b''):
    # A music tool can write a track length short of the track: the track still ends at its end-of-track event.
    return struct.pack('>4sIHHH4sI', b'MThd', 6, 0, 1, 480, b'MTrk', len(track)-understate)+track+tail


def bank(songs, stale=b'\x02\x90\x24'):
    count = len(songs)
    rows, body, cursor = b'', b'', 4+8*count
    for data in songs:
        rows += struct.pack('>II', cursor, len(data))
        padding = -len(data) % 4
        body += data+stale[:padding]
        cursor += len(data)+padding
    return b'S1'+struct.pack('>H', count)+rows+body


def test_banks_of_standard_midi_files_are_found_whole():
    songs = [song(), song(understate=5, tail=b'\xfd'), song()]
    image = bytes(64)+bank(songs)+bytes(64)
    asset, = banks.regions(image)
    assert asset['offset'] == 64 and asset['layout'] == banks.LAYOUT and asset['kind'] == 'music sequence'
    assert [row['notes'] for row in asset['entries']] == [1, 1, 1]
    assert asset['offset']+asset['size'] == asset['entries'][-1]['offset']+asset['entries'][-1]['size']
    assert banks.preview(asset)['fields']['Songs'] == 3
    assert any(a.get('layout') == banks.LAYOUT for a in n64.regions(image))


def test_banks_with_a_broken_track_or_misplaced_file_are_refused():
    broken = bytes.fromhex('00 90 3c 7f 30 f4 3c 00 00 ff 2f 00')  # 0xf4 is no MIDI event
    assert not banks.regions(bytes(64)+bank([song(), song(broken)]))
    assert not banks.regions(bytes(64)+bank([song(tail=bytes(6))]))  # its end-of-track is too far from its end
    image = bytearray(bytes(64)+bank([song(), song()]))
    struct.pack_into('>I', image, 64+12, 4+16+len(song())+8)  # the second file no longer follows the first
    assert not banks.regions(bytes(image))
    silent = bytes.fromhex('00 ff 2f 00')
    assert not banks.regions(bytes(64)+bank([song(silent)]))
