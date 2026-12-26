"""Pucrunch streams, screen maps kept as they are and built-in cheat lists, on synthetic bytes."""
import struct

import pytest

from decompassets import gba
from decompassets.gba import cheat_lists, pucrunch, screen_maps

ROM = 0x08000000
ESCAPE_BITS, LONGEST, MOST = 2, 7, 128


def length(value, longest=LONGEST):
    """An Elias gamma code: ones for the bits that follow, a zero unless there are the most, the bits."""
    count = value.bit_length()-1
    return '1'*count+('0' if count < longest else '')+(f'{value:b}'[1:])


def stream(*codes, table=b'\x55', last='11'):
    """A Pucrunch stream of these bit strings and its end mark, whose escape is `last`. The first escape is 0b11."""
    bits = ''.join(codes)+last+length(2)+length(2*MOST-1)
    bits += '0'*(-len(bits) % 8)
    body = bytes(int(bits[at:at+8], 2) for at in range(0, len(bits), 8))
    first = 0x0900
    return struct.pack('<H2sHBHBBBBHB', first, b'pu', first+len(body)-0x100, 0b11, 0x258, ESCAPE_BITS, LONGEST+1, MOST,
                       0, 0xffff, len(table))+table+body


def literal(*values):
    assert all(value >> 6 != 0b11 for value in values)
    return ''.join(f'{value:08b}' for value in values)


def copy(size, back):
    """`size` bytes from `back` bytes ago."""
    page, low = divmod(back-1, 256)
    if size == 2 and not page:
        return '11'+length(1)+'0'+f'{low ^ 0xff:08b}'
    return '11'+length(size-1)+length(page+1)+f'{low ^ 0xff:08b}'


def run(size, rank):
    """`size` times the byte at `rank`, from 1, in the table."""
    count = size-1
    if count < MOST:
        return '11'+length(1)+'11'+length(count)+length(rank)
    # A long run gives the low byte of its count behind a set bit, then the rest of it.
    return '11'+length(1)+'11'+length(MOST | (count & 0xff) >> 1)+f'{count & 1}'+length((count >> 8)+1)+length(rank)


def test_a_pucrunch_stream_unpacks_literals_copies_runs_and_changed_escapes():
    changed = '11'+length(1)+'10'+'01'+f'{0xc7 & 0x3f:06b}'  # 0xc7 begins like the escape; the next escape is 0b01
    data = stream(literal(1, 2, 3), copy(4, 3), copy(2, 2), run(9, 1), run(600, 1))
    assert pucrunch.decode(data, 0) == (bytes((1, 2, 3, 1, 2, 3, 1, 3, 1))+b'\x55'*609, len(data))
    # A run byte that isn't in the table is spelled out: 32 or more, with three bits after it.
    spelled = '11'+length(1)+'11'+length(4)+length(0xa7 >> 3 | 32)+'111'
    data = stream(literal(9), spelled)
    assert pucrunch.decode(data, 0) == (b'\x09'+bytes((((0xa7 >> 3 | 32) << 3 | 7) & 0xff,))*5, len(data))
    data = stream(literal(1), changed, literal(0x80), last='01')
    assert pucrunch.decode(data, 0) == (b'\x01\xc7\x80', len(data))
    # After the change the end mark needs the new escape, so with the old one the stream has no end.
    assert pucrunch.decode(stream(literal(1), changed), 0) is None


def test_a_pucrunch_stream_must_end_where_its_header_says():
    data = stream(literal(*range(1, 60)))
    assert pucrunch.decode(data, 0)
    longer = bytearray(data+bytes(4))
    struct.pack_into('<H', longer, 4, struct.unpack_from('<H', data, 4)[0]+1)
    assert pucrunch.decode(longer, 0) is None
    assert pucrunch.decode(data[:-1], 0) is None
    for at, value in ((2, ord('q')), (6, 4), (10, 9), (11, 64), (15, 32)):
        wrong = bytearray(data)
        wrong[at] = value
        assert pucrunch.decode(wrong, 0) is None, at
    assert pucrunch.decode(stream(literal(1), copy(3, 2)), 0) is None  # from before the first byte
    assert pucrunch.decode(stream(literal(1), run(3, 2)), 0) is None  # past the table
    assert pucrunch.decode(data, 0, limit=20) is None


def test_pucrunch_streams_are_found_without_a_pointer_at_any_offset():
    data = stream(literal(*(n*7 % 61 for n in range(256))))
    image = b'computer'+bytes(5)+data+data+bytes(64)
    found = [r for r in gba.regions(image) if r['layout'] == pucrunch.LAYOUT]
    assert [(r['offset'], r['size'], r['expanded_size'], r['confidence']) for r in found] == [
        (13, len(data), 256, 'validated'), (13+len(data), len(data), 256, 'validated')]


def test_a_picture_in_a_pucrunch_stream_is_drawn():
    pixels = bytes((x+y//8) % 5 | ((x+y//8+1) % 5) << 4 for y in range(64*8) for x in range(4))
    image = stream(literal(*(value & 0x3f for value in pixels)))
    picture = next(r for r in gba.regions(image) if r['layout'] == pucrunch.IMAGE)
    assert picture['confidence'] == 'tentative' and gba.preview(image, picture, {})['mime'] == 'image/png'
    with pytest.raises(ValueError):
        gba.preview(bytes(len(image)), picture, {})


def screen(attributes=0):
    """A map of 20 by 16 whose picture is 12 tiles wide, blank beside it."""
    entries = [1+row*12+x if x < 12 else 0 for row in range(16) for x in range(20)]
    return struct.pack('<320H', *(entry | attributes for entry in entries))


def pointing(data):
    """An image whose first word points at `data`, with other bytes the next word points at behind it."""
    return struct.pack('<2I', ROM+16, ROM+16+len(data))+bytes(8)+data+b'\xff'*64


@pytest.mark.parametrize('attributes', (0, 0x3000, 0x800))
def test_a_screen_map_the_game_points_at_is_likely(attributes):
    data = screen(attributes)
    listed = [r for r in gba.regions(pointing(data)) if r['layout'] == screen_maps.LAYOUT]
    assert [(r['offset'], r['size'], r['confidence']) for r in listed] == [(16, len(data), 'tentative')]
    assert screen_maps.like(data)


def test_what_only_rises_or_nothing_points_at_is_no_screen_map():
    assert not screen_maps.regions(bytes(16)+screen()+bytes(64), [])
    ramp = struct.pack('<320H', *range(320))
    skipping = struct.pack('<320H', *(n+n//4 for n in range(320)))
    # In a mirrored picture the tiles count down, so ones that count up are something else's numbers.
    mirrored = screen(0x400)
    for data in (ramp, skipping, mirrored):
        assert not screen_maps.like(data) and not screen_maps.regions(pointing(data), [])
    down = struct.pack('<320H', *(0x400 | (12-x+row*12 if x < 12 else 0) for row in range(16) for x in range(20)))
    assert screen_maps.like(down)


def test_a_screen_map_stops_at_what_is_already_known():
    data = screen()
    image = pointing(data)
    assert not screen_maps.regions(image, [(0, len(image))])
    part = screen_maps.regions(image, [(16+400, 16+len(data))])
    assert [(r['offset'], r['size']) for r in part] == [(16, 400)]


def name(text):
    return text.encode().ljust(20)


def cheat(text, flags, *words):
    return struct.pack('<I', flags << 24 | len(words))+name(text)+struct.pack(f'<{len(words)}I', *words)


def cheat_list(*games, count=None):
    out = b'GBA_'+bytes(60)+struct.pack('<I', len(games) if count is None else count)
    for title, *cheats in games:
        out += name(title)+struct.pack('<I', len(cheats))+b''.join(cheats)
    return out


GAMES = (('First Game', cheat('(m)', 0xc0, 1, 2, 3, 4), cheat('Lives', 0x80, 0xabcdef01, 5)),
         ('Second Game', cheat('Slow', 0, 6, 7)))


def test_a_cheat_list_gives_its_games_and_codes():
    data = cheat_list(*GAMES)
    image = bytes(0x100)+data+b'\xff'*64
    listed = next(r for r in gba.regions(image) if r['layout'] == cheat_lists.LAYOUT)
    assert (listed['offset'], listed['size'], listed['confidence']) == (0x100, len(data), 'validated')
    assert listed['label'] == 'Cheat list (2 games, 3 cheats)'
    rows = gba.preview(image, listed, {})['table']['rows']
    assert [(r['game'], r['cheat'], r['master'], r['code']) for r in rows] == [
        ('First Game', '(m)', 'yes', '00000001 00000002 00000003 00000004'),
        ('First Game', 'Lives', '', 'ABCDEF01 00000005'), ('Second Game', 'Slow', '', '00000006 00000007')]


@pytest.mark.parametrize('data', (
    cheat_list(*GAMES, count=3), cheat_list(*GAMES)[:-4], cheat_list(), cheat_list(('No cheats',)),
    cheat_list(('Odd', cheat('One word', 0, 1))), cheat_list(('\x01', cheat('Name', 0, 1, 2))),
    b'GBA_'+bytes(200)))
def test_a_cheat_list_that_does_not_add_up_is_refused(data):
    assert cheat_lists.parse(data, 0) is None
