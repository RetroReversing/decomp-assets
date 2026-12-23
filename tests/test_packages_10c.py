import struct

from decompassets.n64 import lzss_record_archives, sized_mesh_chunks, tiled_jpeg_maps, wad2


def package(order='<'):
    lumps = [(b'ONE', b'abcdefgh', 8, 0), (b'TWO', b'xyz', 40, 2)]
    body, rows = b'', []
    for name, data, unpacked, packing in lumps:
        rows.append(struct.pack(order+'IIIBBH16s', 12+len(body), len(data), unpacked, 66, packing, 0, name))
        body += data+b'\0'*(-len(data) % 4)
    return b'WAD2'+struct.pack(order+'II', len(rows), 12+len(body))+body+b''.join(rows)


def test_wad2_lumps_and_directory_cover_the_package():
    for order in '<>':
        data = package(order)
        found = wad2.regions(bytes(16)+data)
        assert [r['offset'] for r in found] == [16, 16+len(data)-64, 28, 36]
        assert sum(r['size'] for r in found) == len(data)


def test_wad2_refuses_a_lump_past_the_directory_and_overlaps():
    data = bytearray(package())
    struct.pack_into('<I', data, len(data)-32, 500)
    assert wad2.regions(bytes(data)) == []
    data = bytearray(package())
    struct.pack_into('<I', data, len(data)-32, 14)
    assert wad2.regions(bytes(data)) == []


def lzss(members=(b'a'*24, b'b'*10), method=b'LZSS'):
    offset, rows, body = 8+16*len(members), b'', b''
    for data in members:
        rows += struct.pack('>I4sII', offset+len(body), method, 100, len(data))
        body += data
    return struct.pack('>II', len(members), 0)+rows+body


def test_lzss_packages_of_either_method():
    for method in (b'LZSS', b'LHUF'):
        data = lzss(method=method)
        found = lzss_record_archives.regions(bytes(8)+data+bytes(32))
        assert [(r['offset'], r['size']) for r in found] == [(8, 40), (48, 24), (72, 10)]


def test_lzss_refuses_a_gap_before_the_first_member():
    data = bytearray(lzss())
    struct.pack_into('>I', data, 8, 64)
    assert lzss_record_archives.regions(bytes(data)+bytes(64)) == []


def tiled(columns=3, rows=2):
    jpeg = b'\xff\xd8\xff\xe0'+bytes(300)
    body = struct.pack('>4I', 0x40, 16+len(jpeg), columns, rows)+jpeg
    table = struct.pack(f'>{columns*rows}I', *range(16, 16+4*columns*rows, 4))
    return table+struct.pack('>3I', 64*columns, 64*rows, 0x40)+body


def test_tiled_jpeg_map_runs_from_its_table_to_the_body_end():
    data = tiled()
    found = tiled_jpeg_maps.regions(bytes(16)+data+bytes(16))
    assert [(r['offset'], r['size']) for r in found] == [(16, len(data))]


def test_tiled_jpeg_map_refuses_a_wrong_pixel_size_or_offset():
    data = bytearray(tiled())
    struct.pack_into('>I', data, 24, 100)
    assert tiled_jpeg_maps.regions(bytes(data)) == []
    data = bytearray(tiled())
    struct.pack_into('>I', data, 0, 0x10000)
    assert tiled_jpeg_maps.regions(bytes(data)) == []


def mesh_chunk(payload):
    return struct.pack('>3I', 0, 8+len(payload), 2)+b'\xbe\xad\xc0\xde'+payload


def test_mesh_chunks_end_at_the_next_header_or_the_list_end():
    first = mesh_chunk(bytes(range(8))*2)
    last = mesh_chunk(bytes(8)+b'\xdf'+bytes(7))
    found = sized_mesh_chunks.regions(bytes(8)+first+last+bytes(16))
    assert [(r['offset'], r['size']) for r in found] == [(8, len(first)), (8+len(first), len(last))]
    assert sized_mesh_chunks.regions(mesh_chunk(bytes(16))+bytes(32)) == []
