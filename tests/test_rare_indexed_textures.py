"""Bounded recognition and previews for compressed indexed texture banks."""
import zlib

import pytest

from decompassets import formats
from decompassets.n64 import preview
from decompassets.n64 import rare_indexed_textures as textures


def record(*, four=True, bad_index=False):
    indices = bytes([0x01, 0x23, 0x32, 0x10]) if four else bytes([0, 1, 2, 3, 3, 2, 1, 0])
    if bad_index:
        indices = bytes([0xff]) * len(indices)
    compressor = zlib.compressobj(wbits=-15)
    stream = compressor.compress(indices) + compressor.flush()
    return (bytes([0x41, 10 if four else 9, 3]) + b'\x00\x01\xf8\x01\x07\xc1\x00\x3f'
            + bytes([4, 2]) + b'\x11\x73' + len(indices).to_bytes(3, 'big') + stream)


def bank():
    blob = bytearray(b'\x22' * 16)
    offsets = []
    for i in range(16):
        offsets.append(len(blob)-16)
        blob.extend(record(four=i % 2 == 0))
    offsets.append(len(blob)-16)
    blob.extend(bytes((-len(blob)) % 16))
    table = len(blob)
    for offset in offsets:
        blob.extend(b'\x00' + offset.to_bytes(3, 'big') + bytes(4))
    blob.extend(b'\x11\x73\x01\x02\x03\x04\x05\x06')
    return bytes(blob), table


def test_discovers_and_previews_four_and_eight_bit():
    image, table = bank()
    assets = textures.regions(image)
    assert len(assets) == 1
    assert assets[0]['table'] == table
    assert assets[0]['texture_count'] == 16
    assert textures.preview(image, assets[0], {'texture': 0})['details']['format'] == 'ci4'
    assert preview(image, assets[0], {'texture': 1})['details']['format'] == 'ci8'
    with pytest.raises(formats.AssetError):
        textures.preview(image, assets[0], {'texture': 16})


def test_rejects_bad_stream_indices_and_table():
    assert textures._record(record(bad_index=True), 0, len(record(bad_index=True))) is None
    truncated = record()[:-2]
    assert textures._record(truncated, 0, len(truncated)) is None
    image, table = bank()
    assets = textures.regions(image)
    changed = bytearray(image)
    changed[16+13] ^= 0xff
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(changed), assets[0], {'texture': 0})
    changed = bytearray(image)
    changed[table+12] = 1
    assert textures.regions(bytes(changed)) == []
