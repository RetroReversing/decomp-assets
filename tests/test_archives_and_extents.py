import struct
import zlib

from decompassets.n64 import burp_archives, extent_tables, psbi_files


def burp(damage=False):
    deflate = zlib.compressobj(9, zlib.DEFLATED, -15)
    packed = deflate.compress(b'model' * 40)+deflate.flush()
    header = 8+20*2
    stored_at = header+((len(packed)+3) & ~3)
    names_at = stored_at+8
    body = b'Burp'+struct.pack('>I', 2)
    body += struct.pack('>5I', 200+damage, len(packed), names_at, header, 0x04000000)
    body += struct.pack('>5I', 8, 8, 0, stored_at, 0)
    body += packed+bytes(stored_at-header-len(packed))+b'abcdefgh'+b'I\x08A.DOF\0'
    return body+bytes(16)


def test_maps_a_burp_archive_and_its_names():
    found = burp_archives.regions(burp())
    assert [r['kind'] for r in found] == ['data', 'data', 'data', 'strings']
    assert found[1]['label'] == 'Archive file A.DOF'
    assert found[0]['size'] == 48 and found[1]['offset'] == 48


def test_refuses_a_member_that_does_not_inflate_to_its_size():
    assert burp_archives.regions(burp(damage=True)) == []


def psbi(damage=0):
    header = 8+4*(2+3*3)
    sizes = [(5, 20), (8, 30), (3, 9), (6, 12)]
    records, position, data = [], header, b''
    for packed, size in sizes:
        records.append((position, packed, size))
        data += bytes([7])*((packed+3) & ~3)
        position += (packed+3) & ~3
    values = list(records[0][1:])+[v for record in records[1:] for v in record]
    values[2] += damage
    return b'PSBI'+struct.pack(f'>I{len(values)}I', header, *values)+data


def test_maps_a_psbi_file_only_when_its_lumps_chain():
    image = psbi()
    found = psbi_files.regions(image)
    assert len(found) == 1 and found[0]['size'] == len(image)
    assert psbi_files.regions(psbi(damage=4)) == []


def program(count, step=lambda n: 0x1000+16*(n % 11)):
    image = bytearray(0x200000)
    at = 0x100000
    boundaries = [at]
    for n in range(count):
        boundaries.append(boundaries[-1]+step(n))
    for n, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        struct.pack_into('>3I', image, 0x2000+12*n, start, end, 0x80000400)
    return bytes(image), boundaries


def test_maps_the_extents_the_program_lists():
    image, boundaries = program(40)
    found = extent_tables.regions(image)
    assert [(r['offset'], r['offset']+r['size']) for r in found] == list(zip(boundaries, boundaries[1:]))


def test_refuses_short_and_evenly_spaced_tables():
    assert extent_tables.regions(program(20)[0]) == []
    assert extent_tables.regions(program(40, step=lambda n: 0x1000)[0]) == []


def test_names_a_listed_extent_by_its_signature():
    assert extent_tables.content(b'\xff\xd8\xff\xe0', 0) == ('image', 'JPEG image')
    assert extent_tables.content(b'N64 WaveTables \0', 0) == ('audio', 'sound bank')
    assert extent_tables.content(b'plain', 0) == ('data', None)
