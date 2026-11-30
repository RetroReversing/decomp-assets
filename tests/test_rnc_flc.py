import copy
import struct

import pytest

from decompassets import formats
from decompassets.n64 import rnc_flc


def chunk(kind, data):
    return struct.pack('<IH', len(data)+6, kind)+data


def frame(*chunks):
    return chunk(0xf1fa, struct.pack('<H8x', len(chunks))+b''.join(chunks))


def fixture():
    # Four colors and a two-row image; the second frame replaces one pair.
    palette = chunk(4, struct.pack('<HBB', 1, 0, 4)+bytes((0, 0, 0, 255, 0, 0, 0, 255, 0, 0, 0, 255)))
    first = chunk(15, bytes((1, 0xfc, 0, 1, 2, 3, 1, 4, 1)))
    second = chunk(7, struct.pack('<HHBB', 1, 1, 1, 1)+bytes((2, 3)))
    body = frame(palette, first)+frame(second)
    header = bytearray(128)
    struct.pack_into('<I6HI', header, 0, 128+len(body), 0xaf12, 2, 4, 2, 8, 3, 50)
    return bytes(header)+body


def test_frames_preserve_palette_and_apply_word_delta():
    data = fixture()
    info, first = rnc_flc.decode(data, 0)
    _, second = rnc_flc.decode(data, 1)
    assert info == dict(width=4, height=2, frames=2, delay_ms=50)
    assert first[:16] == bytes((0,0,0,255,255,0,0,255,0,255,0,255,0,0,255,255))
    assert second[:16] == bytes((0,0,0,255,0,255,0,255,0,0,255,255,0,0,255,255))
    assert first[16:] == second[16:]


def test_rejects_damaged_chunk_and_out_of_bounds_runs():
    data = fixture()
    for bad in (data[:-1], data[:128]+b'\xff\xff\xff\x7f'+data[132:]):
        with pytest.raises(rnc_flc.InvalidFlc):
            rnc_flc.decode(bad, 0)
    bad = bytearray(data)
    at = bad.find(bytes((1, 0xfc, 0, 1, 2, 3)))
    bad[at+1] = 0xf9
    with pytest.raises(rnc_flc.InvalidFlc):
        rnc_flc.decode(bytes(bad), 0)


def test_delta_skips_lines_repeats_pairs_and_rejects_overflow():
    pixels = bytearray(range(12))
    delta = struct.pack('<HHHBB', 1, 0xffff, 1, 0, 0xfe)+b'\x19\x1a'
    rnc_flc._delta(delta, pixels, 4, 3)
    assert pixels == bytes((0, 1, 2, 3, 25, 26, 25, 26, 8, 9, 10, 11))
    with pytest.raises(rnc_flc.InvalidFlc):
        rnc_flc._delta(struct.pack('<HHHBB', 1, 0xffff, 1, 3, 1)+b'\0\0', pixels, 4, 3)


def test_palette_rejects_overflow_and_invalid_six_bit_colors():
    with pytest.raises(rnc_flc.InvalidFlc):
        rnc_flc._colors(struct.pack('<HBB', 1, 1, 0)+bytes(768), bytearray(768), 0)
    with pytest.raises(rnc_flc.InvalidFlc):
        rnc_flc._colors(struct.pack('<HBB', 1, 0, 1)+bytes((64, 0, 0)), bytearray(768), 2)


def test_region_preview_detects_changed_compressed_source(monkeypatch):
    data = fixture()
    image = b'RNC\x01'+struct.pack('>II', len(data), 1)+bytes(6)+b'x'
    monkeypatch.setattr(rnc_flc.iguana_archive, 'unpack_program', lambda _: data)
    asset, = rnc_flc.regions(image)
    assert asset['frames'] == 2
    result = rnc_flc.preview(image, asset, {'frame': 1})
    assert result['data_url'].startswith('data:image/png;base64,')
    changed = bytearray(image)
    changed[-1] ^= 1
    with pytest.raises(formats.AssetError):
        rnc_flc.preview(bytes(changed), asset, {'frame': 1})
    altered = copy.deepcopy(asset)
    altered['width'] += 1
    with pytest.raises(formats.AssetError):
        rnc_flc.preview(image, altered, {})
