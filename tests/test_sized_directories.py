import struct

from decompassets.n64 import sized_directories


def paired(count=20, stored=12):
    entries, data, offset = b'', b'', 32+8*count
    for _ in range(count-2):
        entries += struct.pack('>IHH', offset, stored*2, stored)
        data += b'\x11'*stored
        offset += stored
    return struct.pack('>II', 2, count)+bytes(24)+entries+bytes(16)+data


def contiguous(count=64, size=4):
    pairs = b''.join(struct.pack('>II', 8*count+i*size, size) for i in range(count))
    return pairs+b'\x11'*count*size


def level(blocks=8):
    data = b'\x22'*(blocks*16)
    table = 16+len(data)
    entries = b''.join(struct.pack('>II', 100+i, 16+i*16) for i in range(blocks))
    body = struct.pack('>I', table)+bytes(12)+data+entries+bytes(8)
    padding = (16-(len(body)+4) % 16) % 16
    return body+bytes(padding)+b'\x05\x00\x00\x00'


def test_paired_directory_claims_its_table_and_files():
    rows = sized_directories.regions(paired())
    assert [(r['offset'], r['size']) for r in rows][:3] == [(0, 192), (192, 12), (204, 12)]
    assert len(rows) == 19


def test_paired_directory_refuses_overlap_and_a_gap_before_the_first_file():
    overlap = bytearray(paired())
    struct.pack_into('>I', overlap, 40, 193)
    assert not sized_directories.regions(bytes(overlap))
    late = bytearray(paired())
    struct.pack_into('>I', late, 32, 196)
    assert not sized_directories.regions(bytes(late))


def test_contiguous_directory_and_its_refusals():
    rows = sized_directories.regions(contiguous())
    assert rows[0]['size'] == 512 and len(rows) == 65
    broken = bytearray(contiguous())
    struct.pack_into('>I', broken, 8*10, 1)
    assert not sized_directories.regions(bytes(broken))
    assert not sized_directories.regions(contiguous(63))


def test_level_files_need_a_neighbour():
    one = level()
    assert not sized_directories.regions(one+bytes(64))
    rows = sized_directories.regions(one+one)
    assert sum(r['size'] for r in rows) == len(one)*2


def test_a_rising_pointer_table_is_not_a_level_file():
    table = 16+256
    words = b''.join(struct.pack('>I', 16+i*4) for i in range(32))
    body = struct.pack('>I', table)+bytes(268)+words+bytes(8)
    one = body+bytes((16-(len(body)+4) % 16) % 16)+b'\x05\x00\x00\x00'
    assert not sized_directories.regions(one+one)
