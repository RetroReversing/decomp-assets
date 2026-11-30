import pytest

from decompassets import formats
from decompassets.n64 import preview, rnc_b1_audio

from .test_rnc import literal_block


def fixture(monkeypatch):
    controls = b'B1' + bytes(134)
    block = bytearray(literal_block(controls))
    block[14] ^= 1  # Some valid streams have a stale packed checksum.
    rows = [dict(relative_offset=i*48, size=45, encoded_size=45, samples=80, book_offset=2,
                 predictors=4, codec='N64 VADPCM', rate=22050) for i in range(8)]
    monkeypatch.setattr(rnc_b1_audio.audio, 'bank', lambda data, offset: {'samples': rows})
    image = bytearray(b'\xff' * 2048)
    image[64:64+len(block)] = block
    for i, row in enumerate(rows):
        for frame in range(5):
            pos = 1024+row['relative_offset']+frame*9
            image[pos:pos+9] = bytes([0x10+i%4])+bytes([i+1]*8)
    return image


def test_output_checked_controls_find_unique_table_and_preview(monkeypatch):
    image = fixture(monkeypatch)
    asset, = rnc_b1_audio.regions(image)
    assert asset['wave_offset'] == 1024
    assert asset['sample_count'] == 8
    result = preview(image, asset, {'sample': 3, 'rate': 16000})
    assert result['media'] == 'audio'
    assert result['details']['rate'] == 16000
    image[1024+7*48+9] = 0x1f
    with pytest.raises(formats.AssetError):
        preview(image, asset, {'sample': 3})
    assert not rnc_b1_audio.regions(image)


def test_rejects_bad_expanded_checksum_and_ambiguous_tables(monkeypatch):
    image = fixture(monkeypatch)
    image[64+12] ^= 1
    assert not rnc_b1_audio.regions(image)
    image = fixture(monkeypatch)
    image.extend(image[1024:1024+8*48])
    assert not rnc_b1_audio.regions(image)


def test_adjacent_four_byte_wave_area_checks_both_controls_and_frames(monkeypatch):
    rows = [dict(relative_offset=i*48, size=45, encoded_size=45, samples=80, book_offset=2,
                 predictors=4, codec='N64 VADPCM', rate=22050) for i in range(8)]
    monkeypatch.setattr(rnc_b1_audio.audio, 'bank', lambda data, offset: {'samples': rows})
    block = literal_block(b'B1' + bytes(134))
    first = 4
    base = (first+len(block)+3) & ~3
    image = bytearray(b'\xff' * first) + block + bytes(base-first-len(block))
    for i in range(8):
        image += b''.join(bytes([0x10+i%4])+bytes([i+1]*8) for _ in range(5))
        if i < 7:
            image += bytes(3)
    end = len(image)
    image += bytes((-end) % 4)
    offset = len(image)
    image += block
    assert base % 4 == 0
    assert rnc_b1_audio._adjacent_base(image, offset, rows, lambda: None) == base
    image[base+48+9] = 0x1f
    assert rnc_b1_audio._adjacent_base(image, offset, rows, lambda: None) is None
    image[base+48+9] = 0x11
    image[end] = 1
    assert rnc_b1_audio._adjacent_base(image, offset, rows, lambda: None) is None
    image[end] = 0
    image[first+12] ^= 1
    assert rnc_b1_audio._adjacent_base(image, offset, rows, lambda: None) is None
