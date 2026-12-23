import base64
import struct
import zlib

import pytest

from decompassets import formats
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


def _lzo(body):
    """An LZO1X stream that is one literal run and the end marker."""
    if len(body) <= 238:
        head = bytes([17+len(body)])
    else:
        extra = len(body)-18
        head = b'\0'+b'\0'*((extra-1)//255)+bytes([(extra-1) % 255+1])
    return head+body+b'\x11\0\0'


def _packed(body, pad=b''):
    return _member(b'H2OS', _lzo(body)+pad, len(body))


def _pixels(result):
    png = base64.b64decode(result['data_url'].split(',', 1)[1])
    width, height = struct.unpack_from('>II', png, 16)
    data = zlib.decompress(png[png.index(b'IDAT')+4:-16])
    return [data[y*(width*4+1)+1:(y+1)*(width*4+1)] for y in range(height)]


def _picture(width, height, code, pixels):
    return struct.pack('>4H', width, height, code, 0)+pixels


RED, BLUE = struct.pack('>H', 0xf801), struct.pack('>H', 0x003f)


def test_expand_wants_the_stated_length_and_at_most_a_pad_byte():
    body = bytes(range(200))*3
    assert tagged_archives.expand(_lzo(body), 600) == body
    assert tagged_archives.expand(_lzo(body)+b'\x07', 600) == body
    assert tagged_archives.expand(_lzo(body)+b'\0\0', 600) is None
    assert tagged_archives.expand(_lzo(body), 601) is None
    assert tagged_archives.expand(_lzo(body)[:-4], 600) is None


def test_pictures_and_their_palettes():
    palette = (RED+BLUE).ljust(512, b'\0')
    indexed = _picture(4, 2, 3, bytes([0, 1, 0, 1, 1, 1, 0, 0]))
    members = [_packed(indexed), _member(b'H2ON', palette), _packed(_picture(2, 2, 0, RED*4)),
               _member(b'H2ON', _picture(4, 1, 2, b'\xff\x0f\xf0\x00')), _packed(b'\1\2\3\4', b'\0'),
               _member(b'H2OS', b'\x05'*9, 100)]
    image = _image(_archive(members))
    rows = {r['label'].split(' (')[0]: r for r in tagged_archives.regions(image)[1:]}
    ci8, colours, rgba, ia8, other, broken = [rows[f'Archive file {n}'] for n in range(6)]
    assert (ci8['kind'], ci8['width'], ci8['height'], ci8['palettes']) == ('image', 4, 2, 1)
    assert colours['kind'] == 'palette'
    assert [rgba['kind'], ia8['kind']] == ['image', 'image']
    assert other['kind'] == 'compressed' and 'exactly its stated length' in other['reason']
    assert broken['kind'] == 'compressed' and 'does not expand' in broken['reason']
    red, blue = b'\xff\0\0\xff', b'\0\0\xff\xff'
    assert _pixels(tagged_archives.preview(image, ci8, {})) == [red+blue+red+blue, blue+blue+red+red]
    assert _pixels(tagged_archives.preview(image, rgba, {})) == [red*2]*2
    assert _pixels(tagged_archives.preview(image, ia8, {}))[0][:4] == b'\xff'*4
    assert _pixels(tagged_archives.preview(image, colours, {}))[0][:8] == red+blue
    with pytest.raises(formats.AssetError):
        tagged_archives.preview(bytes(len(image)), ci8, {})


def test_palette_a_stride_away():
    indexed = _packed(_picture(4, 2, 3, bytes(8)))
    members = [indexed, b'', b'', b'', *[b'']*252, _member(b'H2ON', RED*256), *[_member(b'H2ON', b'z'*8)]*3]
    rows = tagged_archives.regions(_image(_archive(members)))[1:]
    assert rows[0]['kind'] == 'image' and rows[1]['kind'] == 'palette'


def test_indexed_picture_without_a_palette_stays_compressed():
    members = [_packed(_picture(4, 2, 3, bytes(8))), *[_member(b'H2ON', b'z'*8)]*4]
    assert tagged_archives.regions(_image(_archive(members)))[1]['kind'] == 'compressed'


def _texture(width, height, levels, pixels):
    return struct.pack('>IHxBII', width, height, levels-1, 16, 24)+bytes(8)+pixels


def test_record_texture():
    rows = [struct.pack('>4H', *[0xf801]*4), struct.pack('>2H', 0x003f, 0x003f)+struct.pack('>2H', 0xf801, 0xf801)]
    body = _texture(4, 2, 2, b''.join(rows)+RED*2)
    files = [(1, 0, body, len(body)), *[(3, 0, b'\x11'*48, 48)]*7]
    records, data = [], b''
    for kind, flag, stored, expanded in files:
        records.append(struct.pack('>HHIII', kind, flag, len(stored), expanded, len(data)))
        data += stored+bytes(-len(stored) % 2)
    table = struct.pack('>II', len(files), len(data))+b''.join(records)
    image = _image(table+bytes(-len(table) % 16)+data, 0x40)
    first = tagged_archives.regions(image)[1]
    assert (first['kind'], first['width'], first['height']) == ('image', 4, 2)
    red, blue = b'\xff\0\0\xff', b'\0\0\xff\xff'
    # The odd row's two words are exchanged back.
    assert _pixels(tagged_archives.preview(image, first, {})) == [red*4, red*2+blue*2]


def test_record_texture_refused():
    assert tagged_archives.texture(_texture(4, 2, 2, RED*10)) == (4, 2, 24)
    assert tagged_archives.texture(_texture(4, 2, 2, RED*9)) is None
    assert tagged_archives.texture(_texture(6, 2, 1, RED*12)) is None
