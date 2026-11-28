"""Bounded streams and the high-nibble-first IMA decoder."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import stream_ima


def fixture():
    return bytearray(b'prefix'+b''.join(struct.pack('>BBHII', 2, 4, 11025, 32, 0)+bytes([i+1])*32 for i in range(3)))


def test_streams_preview_and_validate_bounds():
    image = fixture()
    bank, = stream_ima.regions(image)
    assert len(bank['samples']) == 3
    result = n64.preview(image, bank, {'sample': 1})
    assert result['media'] == 'audio' and result['details']['rate'] == 11025
    image[bank['samples'][1]['offset']-1] = 1
    with pytest.raises(formats.AssetError):
        stream_ima.preview(image, bank, {'sample': 1})


def test_reject_short_chains_or_invalid_headers():
    image = fixture()
    image[-44] = 3
    assert not stream_ima.regions(image)
    image = fixture()
    image[6+12+32+4:6+12+32+8] = b'\xff'*4
    assert not stream_ima.regions(image)


def test_decoder_uses_standard_ima_nibble_order_and_state():
    assert struct.unpack('<2h', stream_ima.decode(b'\x17', 2)) == (1, 12)
    assert struct.unpack('<2h', stream_ima.decode(b'\x8f', 2, predictor=100, index=0)) == (100, 89)
