"""Boundaries and dictionary transitions of size-prefixed LZW streams."""
from decompassets.n64 import indexed_lzw


def stream(codes, size):
    bits = ''.join(f'{code:0{width}b}' for code, width in codes)
    bits += '0' * (-len(bits) % 8)
    return size.to_bytes(4, 'big') + bytes(int(bits[i:i+8], 2) for i in range(0, len(bits), 8))


def test_literal_reset_and_dictionary_reference():
    packed = stream([(256, 9), (65, 9), (66, 9), (258, 9), (256, 9), (67, 9), (257, 9)], 5)
    assert indexed_lzw.decode(packed) == (b'ABABC', len(packed))


def test_dictionary_width_grows_early():
    codes = [(256, 9)] + [(65, 9)] * 254 + [(65, 10), (257, 10)]
    packed = stream(codes, 255)
    assert indexed_lzw.decode(packed) == (b'A' * 255, len(packed))


def test_invalid_size_code_and_truncation_are_rejected():
    packed = stream([(256, 9), (65, 9), (257, 9)], 1)
    assert indexed_lzw.decode(packed[:-1]) is None
    assert indexed_lzw.decode(stream([(256, 9), (400, 9), (257, 9)], 1)) is None
    assert indexed_lzw.decode(stream([(256, 9), (65, 9), (257, 9)], 2)) is None
    assert indexed_lzw.decode(b'\0\0\0\0' + packed) is None
