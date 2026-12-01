"""MPEG entries bounded by a compressed resource directory."""
import base64
import zlib

import pytest

from decompassets import formats
from decompassets.n64 import compressed_directory_mpeg as audio
from decompassets.n64 import preview


def fixture():
    # MPEG-2 layer III, 24 kbps, 22050 Hz, ten complete frames per entry.
    frame = bytes.fromhex('fff330c0') + bytes(74)
    clip = frame * 10
    stride = (len(clip)+15) & ~15
    offsets = [0] + [0x1000 + stride*i for i in range(17)] + [0]
    directory = bytes(32) + b''.join(x.to_bytes(4, 'big') for x in offsets) + bytes(64)
    compressor = zlib.compressobj(wbits=-15)
    block = b'\x11\x73' + len(directory).to_bytes(3, 'big') + compressor.compress(directory) + compressor.flush()
    image = bytearray(b'\x44'*0x1000 + bytes(stride*16))
    image[0x100:0x100+len(block)] = block
    for at in offsets[1:-2]:
        image[at:at+len(clip)] = clip
    return bytes(image), clip


def test_finds_individual_mpeg_streams_and_previews():
    image, clip = fixture()
    result = audio.regions(image)
    assert len(result) == 1
    assert result[0]['sample_count'] == 16
    sample = preview(image, result[0], {'sample': 1})
    assert sample['mime'] == 'audio/mpeg'
    assert sample['details']['rate'] == 22050
    assert base64.b64decode(sample['data_url'].split(',', 1)[1]) == clip
    with pytest.raises(formats.AssetError):
        preview(image, result[0], {'sample': 16})


def test_rejects_truncated_directory_and_changed_clip():
    image, _ = fixture()
    result = audio.regions(image)
    changed = bytearray(image)
    changed[result[0]['samples'][0]['offset']] = 0
    with pytest.raises(formats.AssetError):
        audio.preview(bytes(changed), result[0], {})
    changed = bytearray(image)
    changed[0x100] = 0
    assert not audio.regions(bytes(changed))
