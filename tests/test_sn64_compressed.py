"""Compressed control banks require validated sequence and sample extents."""
import base64
import io
import struct
import wave
import zlib

import pytest

from decompassets import formats, n64
from decompassets.n64 import sn64_compressed as sn64


def raw(data):
    obj = zlib.compressobj(wbits=-15)
    return obj.compress(data)+obj.flush()


def fixture():
    waves = b'\0'+b'\x77'*8
    sample = struct.pack('>6I', 0, len(waves), 0, 0, 0xffffffff, 0)
    loops = struct.pack('>4H', 1, 0, 0, 1)
    book = struct.pack('>2I256s', 2, 1, bytes(256))
    body = bytes(4+20)+sample+loops+book
    compressed = raw(body)
    compressed += bytes(-len(compressed)%16)
    bank = struct.pack('>4s8I6H2I', b'SN64', 2, 0, 100, 0x1000000, len(compressed), len(body),
                       0, 1, 1, 4, 1, 20, 1, 24, 0, 0)+compressed
    bank += bytes(-len(bank)%16)
    seqdata = raw(bytes(20))
    entry = struct.pack('>HHIII', 1, 0x100, 20, 0, 0)
    directory = raw(entry)
    header = struct.pack('>4s7I', b'SSEQ', 2, 0, 1, 0x1000000, len(directory), len(entry), 0)
    seq = header+directory+seqdata
    seq += bytes(-len(seq)%16)
    return bytearray(bank+seq+waves)


def test_compressed_bank_decodes_observed_sample():
    image = fixture()
    bank, sample, directory = sn64.regions(image)
    assert bank['samples'] == sample['samples']
    assert directory['sequences'][0]['tracks'] == 1
    result = n64.preview(image, bank, {'sample': 0})
    with wave.open(io.BytesIO(base64.b64decode(result['data_url'].split(',')[1]))) as wav:
        assert wav.getnframes() == 16
        assert any(wav.readframes(16))
    image[bank['samples'][0]['offset']] = 15
    assert not sn64.regions(image)
    with pytest.raises(formats.AssetError):
        n64.preview(image, bank, {})


def test_rejects_truncated_controls_and_missing_sample():
    image = fixture()
    image[60] ^= 255
    assert not sn64.regions(image)
    image = fixture()
    assert not sn64.regions(image[:-1])
