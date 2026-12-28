import struct

from decompassets import gba
from decompassets.gba import level_maps, sprite_files

ROM = 0x08000000


def sprite(frames=2, width=16, height=16, animations=1):
    data = 32+20*animations
    power = (width*height//2).bit_length()-1
    head = struct.pack('<I4B6I', frames, width, height, power, 0, animations, 1, data, animations, 32+8*animations,
                       data)
    return head+bytes(data-len(head))+b''.join(bytes([0x11*(n+1)])*(width*height//2) for n in range(frames))


def level(width=30, height=20, tiles=3):
    cells = struct.pack(f'<{width*height}H', *(n % tiles for n in range(width*height)))
    end = 32+tiles*32
    head = struct.pack('<7I2H', end+len(cells), 32, end-32, end, len(cells), 1, 0x100, width, height)
    return head+b''.join(bytes([0x11*n])*32 for n in range(tiles))+cells


def image(*parts):
    """The parts one after another from 0x400, after a 256-colour palette two words name."""
    colours = struct.pack('<256H', *range(256))
    body = colours+b''.join(parts)
    head = struct.pack('<2I', ROM+0x400, ROM+0x600).ljust(0x400, b'\0')
    return head+body+bytes(64)


def test_sprites_and_level_layers_are_found_and_drawn():
    one, two = sprite(), sprite(frames=3, width=32, height=16, animations=3)
    data = image(one, two, level())
    found = {r['offset']: r for r in gba.regions(data) if r.get('layout', '').startswith(('gba-animated', 'gba-map'))}
    at = 0x600
    assert [(found[o]['size'], found[o]['confidence']) for o in (at, at+len(one))] \
        == [(len(one), 'validated'), (len(two), 'validated')]
    layer = found[at+len(one)+len(two)]
    assert layer['size'] == len(level()) and layer['colours'] == [0x400] and '240 by 160' in layer['label']
    assert found[0x400]['kind'] == 'palette'
    for region in (found[at], layer, found[0x400]):
        assert gba.preview(data, region, {})['mime'] == 'image/png'
    assert gba.preview(data, found[at], {'palette': 3})['details']['width'] == 32
    assert gba.preview(data, layer, {'frame': 1})['details']['height'] == 8


def test_a_header_that_does_not_hold_together_is_no_sprite():
    good = sprite()
    for offset, value in ((0, 0), (8, 2), (16, 0x30), (20, 2), (24, 0x2c), (28, 0x30)):
        bad = bytearray(good)
        struct.pack_into('<I', bad, offset, value)
        assert sprite_files.read(bytes(bad), 0) is None, offset
    assert sprite_files.read(good[:-1], 0) is None
    wrong_frame = bytearray(good)
    wrong_frame[6] += 1
    assert sprite_files.read(bytes(wrong_frame), 0) is None
    assert sprite_files.read(good, 0)['size'] == len(good)


def test_a_map_that_names_a_tile_the_block_lacks_is_no_level_layer():
    good = level()
    bad = bytearray(good)
    struct.pack_into('<H', bad, len(bad)-2, 3)
    assert level_maps.read(bytes(bad), 0) is None
    assert level_maps.read(good[:-2], 0) is None
    assert level_maps.read(good, 0)['tiles'] == 3
    assert level_maps.regions(bytes(256)) == []
