import struct
import zlib

from decompassets.n64 import doubled_size_deflate


def packed(raw, stated=None, tag=b'\x00\x12'):
    stated = len(raw) if stated is None else stated
    squeeze = zlib.compressobj(9, zlib.DEFLATED, -15)
    return struct.pack('>I', stated) + struct.pack('<H', stated & 0xffff) + tag + squeeze.compress(raw) + squeeze.flush()


def test_a_file_that_expands_to_its_stated_size_is_found_with_its_extent():
    member = packed(bytes(range(200)) * 3)
    [found] = doubled_size_deflate.regions(b'\xaa' * 16 + member + b'\xaa' * 16)
    assert (found['offset'], found['size'], found['resource_fields']['expanded']) == (16, len(member), 600)


def test_a_wrong_size_a_cut_stream_or_another_tag_is_refused():
    raw = bytes(range(200)) * 3
    assert not doubled_size_deflate.regions(packed(raw, stated=599))
    assert not doubled_size_deflate.regions(packed(raw, stated=601))
    assert not doubled_size_deflate.regions(packed(raw)[:-4])
    assert not doubled_size_deflate.regions(packed(raw, tag=b'\x00\x13'))
