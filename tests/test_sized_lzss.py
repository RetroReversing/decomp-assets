import struct

from decompassets.n64 import sized_lzss


def test_a_stream_ends_where_its_size_is_reached():
    # Eight literals, then one literal and a five-byte match.
    data = bytes(4)+b'LZSS'+struct.pack('<I', 16)+b'\xff'+b'abcdefgh'+b'\x80'+b'i'+struct.pack('<H', 5)+bytes(3)
    found, = sized_lzss.regions(data)
    assert (found['offset'], found['size'], found['expanded_size']) == (4, 8+13, 16)


def test_a_stream_that_runs_out_or_overshoots_is_refused():
    head = b'LZSS'+struct.pack('<I', 32)
    assert sized_lzss.regions(head+b'\xff'+bytes(8)) == []
    assert sized_lzss.regions(head+(b'\0'+b'\x1f\x00'*8)*2) == []
