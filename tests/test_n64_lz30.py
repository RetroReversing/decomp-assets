"""The decoder enforces stream bounds and supports overlapping back-references."""
import struct

import pytest

from decompassets.formats import AssetError
from decompassets.n64 import lz30


@pytest.mark.parametrize('mode', range(4))
def test_literal_then_overlapping_reference(mode):
    # Two literals, then a distance-two, length-six copy. Low control bits
    # choose the split between the distance and length in the reference.
    token = 3 << (14-mode) | 1
    source = bytes((8, 0, 0, 0)) + (0x20000000 | mode).to_bytes(4, 'big')
    source += b'ab' + token.to_bytes(2, 'big') + b'padding'
    result, consumed = lz30.decode(source)
    assert result == b'abababab'
    assert consumed == 12


@pytest.mark.parametrize('source', [
    b'', bytes((1, 0, 0, 1)) + bytes(5),
    bytes((0, 0, 0, 0)) + bytes(5),
    bytes((1, 0, 0, 0)) + bytes(3),
    bytes((1, 0, 0, 0)) + bytes(4),
    bytes((3, 0, 0, 0)) + bytes.fromhex('80000000 0000'),
    bytes((2, 0, 0, 0)) + bytes.fromhex('40000000 61 0000'),
])
def test_invalid_streams_are_rejected(source):
    with pytest.raises(AssetError):
        lz30.decode(source)


def test_output_limit_and_cancellation():
    source = bytes((1, 0, 0, 0)) + bytes(4) + b'a'
    with pytest.raises(AssetError):
        lz30.decode(source, max_output=0)
    def stop():
        raise InterruptedError()
    with pytest.raises(InterruptedError):
        lz30.decode(source, check=stop)


def test_flagged_table_needs_code_pointer_and_valid_first_stream():
    image = bytearray(4096)
    struct.pack_into('>II', image, 0, 0x3c04b000, 0x24840800)
    for index in range(17):
        struct.pack_into('>I', image, 0x100+index*4, index*16 | 1)
    image[0x800:0x809] = bytes((1, 0, 0, 0)) + bytes(4) + b'A'
    assert lz30.descriptors(bytes(image)) == [(0x800+i*16, 0x810+i*16) for i in range(16)]
    for index in (0, 0x100+4, 0x800+3):
        broken = bytearray(image)
        broken[index] ^= 0x80
        assert not lz30.descriptors(bytes(broken))
