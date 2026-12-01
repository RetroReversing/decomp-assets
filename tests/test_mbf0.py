import base64
import io
import struct
import wave

import pytest

from decompassets import formats
from decompassets.n64 import mbf0, uv_sequences

from .test_compact_midi import _sequence
from .test_native_audio import fixture


def _image():
    original, _, base = fixture(raw=True)
    control = bytearray(original[128:base])
    struct.pack_into('>HII', control, 2, 2, 32, 32)
    song = _sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f'))
    start = 64+2*16+16
    control_at = start+len(song)
    table_at = control_at+len(control)
    header = bytearray(start)
    header[:4] = b'MBF0'
    struct.pack_into('>I', header, 4, 2)
    for i in range(2):
        struct.pack_into('>BBBBIII', header, 64+16*i, 0, 0, i, 0, 0, start, len(song))
    struct.pack_into('>4I', header, 96, control_at, len(control), table_at, len(original)-base)
    return bytes(header)+song+control+original[base:]


def test_directory_shares_sequence_and_previews_selected_bank(monkeypatch):
    image = _image()
    asset, = mbf0.regions(image)
    assert [row['bank'] for row in asset['sequences']] == [0, 1]
    used = []
    original = uv_sequences.note_voices
    def capture(events, programs, bank=0, **kwargs):
        used.append(bank)
        return original(events, programs, bank, **kwargs)
    monkeypatch.setattr(uv_sequences, 'note_voices', capture)
    result = mbf0.preview(image, asset, {'sample': 1})
    with wave.open(io.BytesIO(base64.b64decode(result['data_url'].split(',')[1]))) as stream:
        assert any(stream.readframes(stream.getnframes()))
    assert used == [1]
    assert result['details']['mixed_notes'] == 1


def test_malformed_directory_and_changed_preview_are_rejected():
    image = _image()
    asset, = mbf0.regions(image)
    for at, data in [(4, struct.pack('>I', 1025)), (66, b'\xff'),
                     (72, struct.pack('>I', 0)), (96, struct.pack('>I', 0)),
                     (108, struct.pack('>I', 0xffffffff))]:
        damaged = bytearray(image)
        damaged[at:at+len(data)] = data
        assert not mbf0.regions(bytes(damaged))
    changed = bytearray(image)
    changed[66] = 1
    with pytest.raises(formats.AssetError, match='changed'):
        mbf0.preview(bytes(changed), asset, {'sample': 0})
    assert not mbf0.regions(image[:-1])
