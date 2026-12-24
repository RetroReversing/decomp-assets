"""The files of a DPAK archive that aren't pictures, on synthetic bytes: sprites, levels, height maps and demos."""
import struct

import pytest

from decompassets import formats, gba
from decompassets.gba import dpak, gax, levels, sprites, stage_tables

from .test_gba import archive, compress, pad


def plain(data):
    return struct.pack('<I', len(data))+data


def piece(x, y, shape, tiles, palette=0):
    return bytes((x, y, shape, palette, 6+2*len(tiles), 8))+struct.pack(f'<{len(tiles)}H', *tiles)


def frame(*pieces):
    return bytes((len(pieces), 0, 0, 0, 12, 12, 4, 6))+bytes(4)+b''.join(pieces)


def sprite(palette, *animations):
    """A sprite of `animations`, each a list of frames."""
    head = 6+2*len(animations)
    body, offsets = b'', []
    for frames in animations:
        offsets.append(head+2+len(body))
        at, table, stored = 4+4*len(frames), b'', b''
        for one in frames:
            table += struct.pack('<I', at+len(stored))
            stored += one
        body += bytes((len(frames), 1, 0x2a, 0x81))+table+stored
    return struct.pack(f'<3H{len(offsets)}HH', len(offsets), head, 0, *offsets, palette)+body


def sprite_pack(pool=6, last=(5,)):
    records = [sprite(0, [frame(piece(0, 0, 0, (0,)), piece(8, 0, 1, (1, 2, 3, 4)))], [frame(piece(0, 0, 0, (0,)))]*2),
               sprite(1, [frame(piece(0, 0, 0, last))])]
    palettes = 12+4*len(records)
    tiles = palettes+4+2*32
    offsets, at = [], tiles+pool*32
    for record in records:
        offsets.append(at)
        at += len(record)
    colours = struct.pack('<32H', *([0]+[0x1f]*15+[0]+[0x7c00]*15))
    return (struct.pack('<IHHI2I', 0x00010001, len(records), palettes, tiles, *offsets)+struct.pack('<I', 2)+colours
            + b''.join(bytes((0x11*(n+1),))*32 for n in range(pool))+b''.join(records))


def level_pack(cells=(0, 0x4000, 1, 1), packed=True, buckets=None, named=('', 'HERO_ENTITY', 'BOX_ENTITY'), entry=1):
    """One level of one 2 by 2 block layer, with two objects."""
    store = (lambda data: pad(compress(data))) if packed else plain
    strings, offsets = b'', []
    for name in named:
        offsets.append(2*len(named)+2+len(strings))
        strings += name.encode()+b'\0'
    data = bytearray(16)
    data += pad(struct.pack(f'<{len(offsets)+1}H', *offsets, 0)+strings)

    def put(content):
        at = len(data)
        data.extend(content)
        return at

    # Block 0 has a red first column of tiles; block 1 is clear.
    red = [entry | 0x1000 if n % 4 == 0 else 0 for n in range(16)]
    tiles = put(store(bytes(32)+bytes((0x11,))*32))
    grid = put(store(struct.pack('<4H', *cells)))
    blocks = put(store(struct.pack('<32H', *red, *[0]*16)))
    palette = put(store(struct.pack('<256H', *(0x1f if n == 0x21 else 0 for n in range(256)))))
    overlay = put(store(bytes(4)))
    if buckets is None:
        buckets = bytearray(b'\xff'*512)
        buckets[1 ^ 2] = 0  # column 3, row 1 ... keyed by both
        buckets[256] = 1
    chains = put(store(bytes(buckets)))
    objects = put(store(bytes((1, 5 | 0x40, 7, 1, 0, 0, 0, 0, 1, 6, 8, 2, 0, 0, 0, 0))))
    level = put(struct.pack('<4B9I', 1, 0, 0xff, 0, overlay, 0, 0, chains, objects, 0, 0, 0, palette))
    remap = bytes((0, 2, *[0]*14))
    put(struct.pack('<4H', 0, 0, 0xff, 0x100)+remap+bytes((2, 2, 0, 0))+struct.pack('<3I', tiles, grid, blocks))
    struct.pack_into('<4I', data, 0, 1, 0x00010001, 16, level)
    return bytes(data)


def height_map(columns=20, rows=30, tail=b''):
    lists = bytes((0, 2, 0, 5, 6, 3, 6, 6, 0xff))
    first = 2+2*columns
    # Even columns read the whole list, odd ones only its last segment.
    offsets = [first+4*(n % 2) for n in range(columns)]
    return struct.pack(f'<H{columns}H', rows, *offsets)+lists+tail


def demo(pairs=((0, 28), (0x10, 51), (0x90, 65), (0x10, 4), (0, 50), (1, 11), (0, 8), (0x20, 2), (0, 9))):
    return struct.pack('<I', 7)+b''.join(struct.pack('<2H', *p) for p in pairs)+struct.pack('<2H', 0xffff, 3)


def found(*files):
    image = bytes(32)+archive(*map(pad, files))
    return image, gba.regions(image)


def only(regions, layout):
    rows = [r for r in regions if r.get('layout') == layout]
    assert len(rows) == 1
    return rows[0]


def test_a_sprite_pack_gives_every_sprite_its_frames_tiles_and_name():
    image, regions = found(sprite_pack(), level_pack())
    rows = [r for r in regions if r['layout'] == sprites.SPRITE]
    assert [r['label'] for r in rows] == ['Sprite 0: hero (2 animations, 3 frames)',
                                          'Sprite 1: box (1 animation, 1 frame)']
    assert [r['tiles'] for r in regions if r['layout'] == sprites.TILES] == [5, 1]
    assert (rows[0]['preview_settings']['width'], rows[0]['preview_settings']['height']) == (24, 16)
    for row in regions:
        if row['layout'] in (sprites.SPRITE, sprites.TILES, sprites.PALETTES):
            shown = gba.preview(image, row, {})['details']
            assert (shown['width'], shown['height']) == (row['preview_settings']['width'], row['preview_settings']['height'])
    assert gba.preview(image, rows[0], {'frame': '2'})['details']['note'] == 'Animation 2 of 2, frame 2 of 2.'
    with pytest.raises(formats.AssetError):
        gba.preview(image, rows[0], {'frame': 3})
    assert any(r['label'].endswith('file 0 (sprite pack)') for r in regions)


def test_sprites_without_a_matching_list_of_names_keep_their_number():
    _, regions = found(sprite_pack(), level_pack(named=('', 'HERO_ENTITY', 'BOX_ENTITY', 'MORE_ENTITY')))
    assert [r['label'].split(' (')[0] for r in regions if r['layout'] == sprites.SPRITE] == ['Sprite 0', 'Sprite 1']


@pytest.mark.parametrize('data', [sprite_pack(pool=7), sprite_pack(pool=5), sprite_pack(last=(9,)),
                                  sprite_pack()[:-1], sprite_pack()[:40]])
def test_a_sprite_pack_with_a_tile_left_over_or_out_of_bounds_is_refused(data):
    assert sprites.regions(data, 0, len(data), 'pack') == []


@pytest.mark.parametrize('packed', [True, False])
def test_a_level_pack_gives_layers_objects_and_names(packed):
    image, regions = found(level_pack(packed=packed))
    layer = only(regions, levels.LAYER)
    assert (layer['frames'], layer['preview_settings']['width'], layer['preview_settings']['height']) == (1, 64, 64)
    assert gba.preview(image, layer, {})['details']['note'] == 'The whole layer.'
    assert gba.preview(image, only(regions, levels.PALETTE), {})['mime'] == 'image/png'
    table = gba.preview(image, only(regions, levels.OBJECTS), {})['table']
    assert [(r['name'], r['x'], r['y'], r['layer']) for r in table['rows']] == [('HERO', 69, 39, 1), ('BOX', 70, 40, 0)]
    assert [r['name'] for r in gba.preview(image, only(regions, levels.NAMES), {})['table']['rows']] == ['', 'HERO', 'BOX']


def test_a_layer_draws_flipped_blocks_in_its_own_palettes():
    data = level_pack()
    (_, level), = levels.read(data, levels.names(data)[0])
    layer = level['layers'][0]
    rows = levels._draw(layer, gba.canvas.colours(level['palette'][1]), 0, 2, 1)
    red = bytes((255, 0, 0, 255))
    assert len(rows) == 64 and len(rows[0]) == 64*4
    # Block 0's left column is red; the cell beside it is the same block mirrored, so red on its right.
    assert rows[0] == red*8+bytes(48*4)+red*8
    assert rows[32] == bytes(64*4)
    layer['cells'] = (0x8000, 1, 1, 1)
    assert levels._draw(layer, gba.canvas.colours(level['palette'][1]), 0, 2, 2)[0] == red*4+bytes(28*4)


@pytest.mark.parametrize('data', [level_pack(cells=(0, 0, 0, 2)), level_pack(entry=2), level_pack(cells=(0,)*4, buckets=b'\xff'*512),
                                  level_pack(buckets=b'\0'+b'\xff'*255+b'\0'+b'\xff'*255)])
def test_a_level_with_a_wrong_cell_tile_or_object_chain_is_refused(data):
    assert levels.regions(data, 0, len(data), 'pack') == []


def test_a_long_layer_is_shown_whole_and_in_sections():
    layer = dict(width=241, height=19)
    assert (levels._step(layer), levels.sections(layer)) == (3, 9)
    assert levels._kept(241, 3)*levels._kept(19, 3) <= formats.MAX_PIXELS


def test_height_maps_and_demos_are_told_apart():
    image, regions = found(height_map(), demo())
    heights, recorded = only(regions, stage_tables.HEIGHTS), only(regions, stage_tables.DEMO)
    assert (heights['kind'], recorded['kind']) == ('collision', 'demo')
    assert gba.preview(image, heights, {})['details']['width'] == heights['preview_settings']['width'] == 80
    shown = gba.preview(image, recorded, {})
    assert shown['fields'] == {'Random seed': 7, 'Frames': 228, 'Seconds': 3.8}
    assert shown['table']['rows'][2] == dict(buttons='Right + Down', frames=65, from_second=1.32, index=2)


@pytest.mark.parametrize('data', [
    height_map(tail=bytes(8)),  # bytes no list covers
    height_map()[:-3],  # the list has no end
    height_map(columns=8),
    demo(((0x30, 5), (0, 5))*6),  # left and right at once
    demo(((0, 5), (0, 5))*6),  # a change that changes nothing
    demo()[:-4],
    bytes(64),
])
def test_what_only_resembles_a_height_map_or_demo_stays_unnamed(data):
    assert stage_tables.regions(data, 0, len(data), 'file') == []


def test_the_files_come_after_what_is_known_about_their_bytes():
    _, regions = found(sprite_pack(), b'other data!!')
    kinds = [r['kind'] for r in regions]
    assert kinds.index('archive file') == len(kinds)-2
    assert regions[-1]['label'].endswith('file 1') and regions[-1]['layout'] == dpak.LAYOUT


def instruments(count=5, wrong=False):
    image, starts = bytearray(b'GAX Sound Engine v3'+b'\0'), []
    for n in range(count):
        starts.append(len(image))
        image += bytes(16+4*n)
        base = gax.ROM_BASE+starts[-1]
        image += struct.pack('<4I', base, base+4, 0x101, base+8)
    image += struct.pack(f'<{count}I', *(gax.ROM_BASE+s+8 for s in (starts[::-1] if wrong else starts)))
    return bytes(image)+bytes(16)


def test_instruments_need_their_table_of_pointers():
    row = only(gba.regions(instruments()), gax.INSTRUMENTS)
    assert row['offset'] == 20 and row['size'] == len(instruments())-20-16
    assert gba.regions(instruments(wrong=True)) == [] == gba.regions(instruments(count=3))
