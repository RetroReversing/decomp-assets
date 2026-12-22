import struct

from decompassets.n64 import counted_directories


def build(lengths):
    offset = 8+8*len(lengths)
    pairs, data = b'', b''
    for length in lengths:
        pairs += struct.pack('<II', offset, length*3)
        data += b'\x11'*length
        offset += length
    return struct.pack('<II', len(lengths), len(lengths))+pairs+data


def test_directory_and_the_files_before_the_last_are_claimed():
    rows = counted_directories.regions(build([4]*8))
    assert [r['size'] for r in rows] == [72]+[4]*7


def test_refuses_falling_offsets_and_short_directories():
    image = bytearray(build([4]*8))
    struct.pack_into('<I', image, 24, 72)
    assert not counted_directories.regions(bytes(image))
    assert not counted_directories.regions(build([4]*7))
