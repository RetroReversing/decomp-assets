import struct

from decompassets.n64 import tagged_archives


def _member(tag, body, expanded=None):
    return tag+struct.pack('>I', len(body) if expanded is None else expanded)+body


def _archive(members):
    count = len(members)+1
    offsets, position = [], 2+4*count
    for member in members:
        offsets.append(position)
        position += len(member)
    offsets.append(position)
    return struct.pack(f'>H{count}I', count, *offsets)+b''.join(members)


def _members():
    return [_member(b'H2OS', b'\x07\x01\x02\x03', 600), _member(b'H2ON', bytes(range(32))), b'',
            _member(b'H2ON', b'abc')+b'\0', _member(b'H2OS', b'\x05'*9, 100), _member(b'H2ON', b'z'*8)]


def _image(body, at=64):
    return bytes(at)+body+bytes(64)


def test_offset_archive_members_and_table():
    body = _archive(_members())
    rows = tagged_archives.regions(_image(body))
    table, *files = rows
    assert (table['offset'], table['size'], table['confidence']) == (64, 2+4*7, 'validated')
    assert [r['kind'] for r in files] == ['compressed', 'archive file', 'archive file', 'compressed', 'archive file']
    assert files[0]['expanded_size'] == 600
    assert files[-1]['offset']+files[-1]['size'] == 64+len(body)


def test_offset_archive_refused():
    members = _members()
    assert not tagged_archives.regions(_image(_archive([*members, b'NOPE1234'])))
    short_stored = [*members[:1], _member(b'H2ON', b'x'*8, 40), *members[2:]]
    assert not tagged_archives.regions(_image(_archive(short_stored)))
    broken = bytearray(_archive(members))
    broken[2:6] = struct.pack('>I', 3)
    assert not tagged_archives.regions(_image(bytes(broken)))


def _directory(files, gap=b'\0\0'):
    records, data = [], b''
    for kind, flag, stored, expanded in files:
        records.append(struct.pack('>HHIII', kind, flag, stored, expanded, len(data)))
        data += b'\x11'*stored+gap
    table = struct.pack('>II', len(files), len(data))+b''.join(records)
    return table+bytes(-len(table) % 16)+data


FILES = [(1, 1, 30, 90)]*3+[(3, 0, 48, 48)]*3+[(2, 1, 12, 12)]*2


def test_record_directory():
    body = _directory(FILES)
    table, *files = tagged_archives.regions(_image(body, 0x40))
    assert table['size'] == 8+16*len(FILES)
    assert [r['kind'] for r in files] == ['compressed']*3+['archive file']*5
    start = 0x40+(8+16*len(FILES)+15)//16*16
    assert files[0]['offset'] == start
    assert all(b['offset'] == a['offset']+a['size']+2 for a, b in zip(files, files[1:]))


def test_record_directory_refused():
    assert not tagged_archives.regions(_image(_directory(FILES, gap=b'\x01\x00')))
    assert not tagged_archives.regions(_image(_directory([(1, 0, 30, 90), *FILES])))
    assert not tagged_archives.regions(_image(_directory(FILES[:4])))
    truncated = _directory(FILES)[:-40]
    assert not tagged_archives.regions(bytes(0x40)+truncated)
