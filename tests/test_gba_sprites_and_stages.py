"""Sprite tables, block stages, BIOS streams and code-loaded colours, on synthetic bytes."""
import struct

import pytest

from decompassets import gba
from decompassets.gba import bios, canvas, loads, pictures, sprite_frames, tile_stages

ROM = 0x08000000


class Image:
    """A cartridge laid out piece by piece; `put` gives back where a piece went."""

    def __init__(self, size=0x20000):
        self.data, self.at = bytearray(size), 0x4000

    def put(self, data, align=4):
        self.at = -(-self.at//align)*align
        start, self.at = self.at, self.at+len(data)
        self.data[start:self.at] = data
        return start

    def code(self, start, *halfwords):
        struct.pack_into(f'<{len(halfwords)}H', self.data, start, *halfwords)

    def words(self, start, *words):
        struct.pack_into(f'<{len(words)}I', self.data, start, *words)


def pointers(*places):
    return struct.pack(f'<{len(places)}I', *(ROM+at for at in places))


def palette(first):
    return struct.pack('<256H', *((first+n*37) & 0x7fff for n in range(256)))


def dma(image, start, source, target, control):
    """push; ldr r0..r3 with the channel, source, destination and control; str each; pop."""
    image.code(start, 0xb500, 0x4804, 0x4904, 0x4a05, 0x4b05, 0x6001, 0x6042, 0x6083, 0xbd00)
    image.words(start+0x14, loads.DMA, ROM+source, target, control)


def run_lengths(data, order='little'):
    out, at = b'\x30'+len(data).to_bytes(3, order), 0
    literal = b''

    def flush():
        nonlocal out, literal
        while literal:
            out += bytes((len(literal[:128])-1,))+literal[:128]
            literal = literal[128:]

    while at < len(data):
        length = 1
        while at+length < len(data) and data[at+length] == data[at] and length < 130:
            length += 1
        if length >= 3:
            flush()
            out += bytes((0x80 | length-3, data[at]))
        else:
            literal += data[at:at+length]
        at += length
    flush()
    return out


def lz77(data):
    """Copies of the 16 bytes before where they repeat, else literals."""
    out, at = b'\x10'+len(data).to_bytes(3, 'little'), 0
    while at < len(data):
        flags, body = 0, b''
        for bit in range(8):
            if at >= len(data):
                break
            if at >= 16 and data[at:at+16] == data[at-16:at] and at+16 <= len(data):
                flags |= 0x80 >> bit
                body += bytes((13 << 4, 15))
                at += 16
            else:
                body += data[at:at+1]
                at += 1
        out += bytes((flags,))+body
    return out


def test_the_streams_of_the_bios_unpack_to_their_size_and_end():
    data = bytes(range(16))*8+bytes(200)+b'abc'*5
    for pack, unpack in ((lz77, bios.lz77), (run_lengths, bios.run_lengths)):
        packed = pack(data)
        assert unpack(packed+b'tail', 0) == (data, len(packed))
        assert unpack(packed[:-2], 0) is None
    assert bios.run_lengths(run_lengths(data, 'big'), 0, order='big')[0] == data


def test_a_stream_needs_a_pointer_an_encoder_and_padding():
    data = bytes(range(16))*8+bytes(200)
    for pack in (lz77, run_lengths):
        image = Image()
        at = image.put(pack(data))
        assert bios.find(bytes(image.data)) == {}
        image.put(pointers(at))
        assert list(bios.find(bytes(image.data))) == [at]
        end = bios.find(bytes(image.data))[at][2]
        if end % 4:
            image.data[end] = 1
            assert bios.find(bytes(image.data)) == {}
    # Two runs of one value, and a run inside a literal block: no encoder writes these.
    assert bios.run_lengths(b'\x30\x08\0\0\x81\x05\x81\x05', 0, strict=True) is None
    assert bios.run_lengths(b'\x30\x08\0\0\x07\1\1\1\1\1\1\1\1', 0, strict=True) is None


def test_a_copy_through_the_dma_channel_gives_the_place_size_and_target():
    image = Image()
    source = image.put(palette(1))
    dma(image, 0x1000, source, loads.OBJ_PALETTE, 0x80000100)
    dma(image, 0x1100, source, loads.PALETTE, 0x81000100)  # a fill: one colour, over and over
    assert loads.find(bytes(image.data)) == [
        dict(function=0x1000, source=source, target=loads.OBJ_PALETTE, size=512, how='DMA')]
    found = [r for r in gba.regions(bytes(image.data)) if r['layout'] == pictures.PALETTE]
    assert [(r['offset'], r['size'], r['label']) for r in found] == [(source, 512, 'Sprite palette (256 colours)')]
    assert gba.preview(bytes(image.data), found[0], {})['details']['width'] == 128


def test_each_case_of_a_jump_table_is_followed():
    image = Image()
    colours = [image.put(palette(n*100)) for n in range(3)]
    start, table, cases = 0x1000, 0x1014, 0x1020
    # push; ldr r1, =table; adds r0, r0, r1; ldr r0, [r0]; mov pc, r0
    image.code(start, 0xb500, 0x4902, 0x1840, 0x6800, 0x4687)
    image.words(start+12, ROM+table)
    for n, source in enumerate(colours):
        case = cases+n*0x40
        image.words(table+n*4, ROM+case)
        dma(image, case, source, loads.OBJ_PALETTE, 0x80000100)
        image.code(case, 0x46c0)  # Not a function of its own: a nop where the push was.
    assert [(c['source'], c['function']) for c in loads.find(bytes(image.data))] == [(c, start) for c in colours]


def test_a_called_unpacker_gives_the_target_of_its_stream():
    image = Image()
    source = image.put(run_lengths(bytes(range(16))*8+bytes(200)))
    image.code(0x1000, 0xb500, 0x4803, 0x4903, 0xf000, 0xf87b, 0xbd00)
    image.words(0x1010, ROM+source, loads.OBJ_TILES)
    image.code(0x1100, 0xdf15, 0x4770)
    assert loads.find(bytes(image.data)) == [
        dict(function=0x1000, source=source, target=loads.OBJ_TILES, size=None, how='RL')]


def frame(tiles, value):
    return bytes((value+n) % 15+1 | ((value+n) % 15+1) << 4 for n in range(tiles*32))


def definition(*pieces):
    return struct.pack('<3H', len(pieces), 32, 32)+b''.join(struct.pack('<3H2h', *p) for p in pieces)


def sprite_image(*, tiles=4, sprites=5, banks=True):
    """Sprites of three frames that share a definition: one 16 by 16 piece, and an 8 by 8 one beside it."""
    image, table = Image(), []
    pieces = definition((tiles, 0, 1, -8, -8), (1, 0, 0, 8, -8))
    for n in range(sprites):
        first = image.put(frame(5, n), 2)
        shared = image.put(pieces, 2)
        rest = [image.put(frame(5, n+k), 2) for k in (1, 2)]
        table.append(([first, *rest], [shared]))
    # One more whose frames have a definition each.
    pairs = [(image.put(frame(5, n), 2), image.put(pieces, 2)) for n in range(2)]
    table.append(tuple(map(list, zip(*pairs))))
    places = [at for frames, listed in table for at in frames+listed]
    start = image.put(pointers(*places))
    at = start
    for n, (frames, listed) in enumerate(table):
        if banks:
            image.put(struct.pack('<2BI', n, 2, 0)+pointers(at, at+4*len(frames)), 4)
            image.at += 2
            record = image.at-2-14
            image.data[record:record+16] = struct.pack('<2x2B4x', n, 2)+pointers(at, at+4*len(frames))
        at += 4*(len(frames)+len(listed))
    return image, start, table


def test_a_sprite_table_gives_each_sprite_its_frames_bank_and_colours():
    image, start, table = sprite_image()
    colours = image.put(palette(3))
    dma(image, 0x1000, colours, loads.OBJ_PALETTE, 0x80000100)
    data = bytes(image.data)
    found = gba.regions(data)
    assert [(r['offset'], r['size']) for r in found if r['layout'] == sprite_frames.TABLE] == [(start, 6*4*4)]
    sprites = [r for r in found if r['layout'] == sprite_frames.LAYOUT]
    assert [(r['frames'], r['banks']) for r in sprites] == [(3, [n]) for n in range(5)]+[(2, [5])]
    # A sprite's region runs from its first frame to its last, its definition among them.
    assert (sprites[0]['offset'], sprites[0]['size']) == (table[0][0][0], 3*160+26)
    assert sprites[2]['colours'] == [colours+2*32]
    shown = gba.preview(data, sprites[2], {'frame': '2'})
    assert (shown['details']['width'], shown['details']['height']) == (24, 16)
    assert shown['details']['note'].startswith('Frame 3 of 3.')


def test_a_piece_with_other_tiles_than_its_shape_makes_is_no_definition():
    image, *_ = sprite_image(tiles=3)
    assert sprite_frames.regions(bytes(image.data), []) == []
    image, *_ = sprite_image(banks=False)
    found = sprite_frames.regions(bytes(image.data), [])
    assert found[1]['banks'] == found[1]['colours'] == []
    assert 'greys' in gba.preview(bytes(image.data), found[1], {})['details']['note']


def test_frames_that_run_into_each_other_are_refused():
    image, start, table = sprite_image()
    for n in range(24):
        at = start+n*4
        value = struct.unpack_from('<I', image.data, at)[0]
        if value-ROM in {f for frames, _ in table for f in frames[1:]}:
            image.words(at, value-64)
    found = sprite_frames.regions(bytes(image.data), [])
    assert all(r.get('frames', 1) == 1 for r in found)


def stage_image(*, wide=32, high=16, block=1, entry=0x2001):
    image = Image()
    colours = image.put(palette(9))
    parts = []
    for n in range(2):
        tiles = image.put(run_lengths(bytes(32)+frame(3, n)+bytes(64), 'big'), 2)
        blocks = image.put(struct.pack('<8H', 0, 0, 0, 0, entry, 0x2402, 0x2803, 1), 2)
        cells = [0]*(wide*high//4)
        cells[-1] = block
        parts.append((image.put(struct.pack(f'<{len(cells)}H', *cells), 2), blocks, tiles))
    attributes = image.put(bytes(wide*high))
    record = image.put(pointers(parts[0][0], parts[1][0], attributes)+struct.pack('<2H', wide, high)
                       + pointers(parts[0][2], parts[1][2])+bytes(4)+pointers(colours, parts[0][1], parts[1][1]))
    return image, record, colours


def test_a_stage_gives_its_layers_palette_and_attributes():
    image, record, colours = stage_image()
    data = bytes(image.data)
    found = [r for r in gba.regions(data) if r['layout'].startswith('gba-stage')]
    assert [r['kind'] for r in found] == ['container', 'palette', 'collision', 'image', 'data', 'data', 'image',
                                          'data', 'data']
    assert found[0]['offset'] == record and found[1]['offset'] == colours and found[2]['size'] == 32*16
    layers = [r for r in found if r['layout'] == tile_stages.LAYER]
    details = gba.preview(data, layers[1], {})['details']
    assert (details['width'], details['height']) == (256, 128)
    assert 'stored order' in gba.preview(data, layers[1], {'frame': 1})['details']['note']
    assert gba.preview(data, found[1], {})['details']['height'] == 128
    # The last block of the map is drawn from its own four entries.
    stage = tile_stages.read(data, record)
    lines = tile_stages._draw(stage, stage['layers'][0], canvas.colours(data[colours:colours+512]), (30, 14, 32, 16), 1)
    bank = canvas.colours(data[colours:colours+512])[32:48]
    assert lines[0][:32] == canvas.tile(stage['layers'][0]['tiles'], 1, bank)[0]


@pytest.mark.parametrize('wrong', [dict(wide=33), dict(entry=0x2010), dict(block=0xffff)])
def test_a_stage_whose_parts_do_not_fit_is_refused(wrong):
    assert stage_image() and tile_stages.find(bytes(stage_image()[0].data))
    assert tile_stages.find(bytes(stage_image(**wrong)[0].data)) == []


def test_the_view_of_a_large_layer_is_made_smaller_with_full_size_sections():
    assert tile_stages._sections(256, 128) == 1
    assert tile_stages._step(1600, 1200) == 2 and tile_stages._sections(1600, 1200) == 1+2*2


def rings(width, height):
    """A picture with edges that go on from row to row."""
    return [[1+int(((x-width/2)**2+(y-height/2)**2)**0.5/3) % 14 for x in range(width)] for y in range(height)]


def tiled(rows, depth):
    out = bytearray()
    for y in range(0, len(rows), 8):
        for x in range(0, len(rows[0]), 8):
            for row in rows[y:y+8]:
                line = row[x:x+8]
                out += bytes(line) if depth == 8 else bytes(a | b << 4 for a, b in zip(line[::2], line[1::2]))
    return bytes(out)


def test_the_edges_of_a_picture_tell_its_shape():
    bitmap = bytes(c for row in rings(240, 160) for c in row)
    assert pictures.shape(bitmap)['what'] == 'full-screen picture'
    for depth in (4, 8):
        look = pictures.shape(tiled(rings(128, 64), depth))
        assert (look['tiled'], look['depth'], look['width'], look['height']) == (True, depth, 128, 64)
    screen = struct.pack('<1024H', *(0x1000 | n % 700 for n in range(1024)))
    assert pictures.shape(screen) is None and pictures.shape(palette(5)) is None
    assert pictures.shape(bytes(4096)) is None


def test_an_unpacked_picture_takes_the_colours_its_function_loads():
    image = Image()
    source = image.put(run_lengths(bytes(c for row in rings(240, 160) for c in row)))
    colours = image.put(palette(7))
    dma(image, 0x1000, colours, loads.PALETTE, 0x80000100)
    image.words(0x1024, ROM+source)
    data = bytes(image.data)
    stream, picture = (r for r in gba.regions(data) if r['offset'] == source)
    assert (stream['kind'], stream['confidence']) == ('compressed', 'validated')
    assert (picture['kind'], picture['confidence'], picture['colours']) == ('image', 'tentative', [colours])
    shown = gba.preview(data, picture, {'palette': 'none'})
    assert (shown['details']['width'], shown['details']['height']) == (240, 160)


def test_only_the_first_of_256_colours_is_clear():
    raw = palette(1)
    clear = [n for n, c in enumerate(canvas.chosen(raw, dict(colours=[0]), {}, 256)[0]) if not c[3]]
    assert clear == [0]
    assert all(c[3] for c in canvas.chosen(raw, dict(colours=[0]), {}, 256, opaque=True)[0])
