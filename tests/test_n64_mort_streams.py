import base64
import struct

from decompassets import n64
from decompassets.n64 import mort_streams


def clip():
    return struct.pack('>4sHHII', b'MORT', 4, 12000, 4, 7)


def test_consecutive_clips_make_a_playable_bank():
    data = bytes(16) + clip() + clip()
    asset = next(a for a in n64.regions(data) if a.get('layout') == mort_streams.LAYOUT)
    assert asset['sample_count'] == 2
    preview = n64.preview(data, asset, {'sample': 1})
    assert preview['media'] == 'audio'
    assert base64.b64decode(preview['data_url'].split(',', 1)[1]).startswith(b'RIFF')


def test_truncated_or_isolated_clip_is_not_a_bank():
    assert not mort_streams.regions(bytes(16) + clip())
    assert not mort_streams.regions(bytes(16) + clip() + clip()[:-1])


def test_one_long_clip_at_the_end_of_the_data_is_tentative():
    words = 1100
    one = struct.pack('>4sHHI', b'MORT', 4, 16000, words)+bytes(words*4-12)
    data = struct.pack('>II', 1, 0x01000008)+one+b'\xff'*128
    rows = mort_streams.regions(data)
    assert [(row['offset'], row['size'], row['confidence']) for row in rows] == [(8, words*4, 'tentative'), (0, 8, 'tentative')]
    assert not mort_streams.regions(data[:-128]+b'\x01'*128)
