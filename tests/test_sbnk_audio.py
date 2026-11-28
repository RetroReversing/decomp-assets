import base64
import io
import struct
import wave

import pytest

from decompassets.formats import AssetError
from decompassets.n64 import sbnk_audio


def block(count=6, step=0):
    raw = bytearray(192)
    struct.pack_into('>HhhB', raw, 0, count, 1, 100, step)
    raw[7:9] = bytes.fromhex('01f8')
    return bytes(raw)


def image(blocks=1, count=6):
    body = b''.join(block(count) for _ in range(blocks))
    header = b'SBNKBB2!N64!' + struct.pack('>II', 2, 1)
    entry = struct.pack('>BBHHHII', 2, 2, 22050, blocks, blocks*count & 0xffff, 0, 36)
    return header + entry + body


def test_predictive_block_and_playable_bank():
    decoded = sbnk_audio.decode_block(block())
    assert struct.unpack('<6h', decoded) == (0, 100, 100, 107, 100, 44)
    rom = image()
    assets = sbnk_audio.regions(rom)
    assert len(assets) == 2 and len(assets[0]['samples']) == 1
    result = sbnk_audio.preview(rom, assets[0], {'sample': 0})
    wav = base64.b64decode(result['data_url'].split(',', 1)[1])
    with wave.open(io.BytesIO(wav)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (22050, 1, 6)
        assert w.readframes(6) == decoded
    assert sbnk_audio.preview(rom, assets[1], {})['details']['original_samples'] == 6


def test_bounded_directory_and_audio_frame_validation():
    rom = image()
    assert not sbnk_audio.regions(rom[:-1])
    bad = bytearray(rom); bad[20] = 3
    assert not sbnk_audio.regions(bad)
    bad = bytearray(rom); bad[36+6] = 89
    assert not sbnk_audio.regions(bad)
    bad = bytearray(rom); bad[20+15] += 4
    assert not sbnk_audio.regions(bad)
    asset = sbnk_audio.regions(rom)[0]
    with pytest.raises(AssetError):
        sbnk_audio.preview(bytes(bad), asset, {})
    with pytest.raises(ValueError):
        sbnk_audio.decode_block(block(step=89))


def test_sample_count_wrap_and_last_partial_block():
    full = block(368)
    tail = block(42)
    count = 179*368+42
    header = b'SBNKBB2!N64!' + struct.pack('>II', 2, 1)
    entry = struct.pack('>BBHHHII', 2, 0, 11025, 180, count & 0xffff, 0, 36)
    rom = header + entry + full*179 + tail
    size, samples = sbnk_audio.bank(rom, 0)
    assert size == len(rom) and samples[0]['samples'] == count
    altered = bytearray(rom); altered[36:38] = (367).to_bytes(2, 'big')
    assert sbnk_audio.bank(altered, 0) is None
