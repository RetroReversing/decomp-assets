"""TLUT mode, rather than tile format alone, selects indexed texel fetches."""
import struct

import pytest

from decompassets.n64 import display_lists


def commands(tile_fmt, size, mode):
    # A 32x32 four-bit tile loaded through a 16-bit load tile and a TLUT.
    tile = 0xf5000400 | (tile_fmt << 21) | (size << 19)
    out = [(0xba000e02, mode << 14), (0xfd100000, 0x80002000), (0xf5100000, 0x07000000),
           (0xe6000000, 0), (0xf3000000, 0x070ff400), (0xe7000000, 0),
           (tile, 0), (0xf2000000, 0x0007c07c), (0xfd100000, 0x80002200),
           (0xe8000000, 0), (0xf5000100, 0x07000000), (0xe6000000, 0),
           (0xf0000000, 0x0703c000), (0xe7000000, 0), (0xbf000000, 0x00000204), (0xb8000000, 0)]
    return b''.join(struct.pack('>II', *c) for c in out)


@pytest.mark.parametrize('tile_fmt', [0, 2, 3, 4])
@pytest.mark.parametrize('mode,palette', [(2, 'rgba5551-be'), (3, 'ia16')])
def test_explicit_lookup_mode_overrides_four_bit_tile_format(tile_fmt, mode, palette):
    data = commands(tile_fmt, 0, mode)
    items = list(display_lists._textures(data, dict(start=0, end=len(data)-8)))
    assert items
    item = items[0]
    assert (item['fmt'], item['width'], item['height'], item['bytes']) == ('ci4', 32, 32, 512)
    assert item['palette_address'] == 0x2200 and item['palette_format'] == palette


def test_without_lookup_mode_does_not_infer_rgba4_palette():
    for tile_fmt in (0, 2):
        data = commands(tile_fmt, 0, 0)
        assert not list(display_lists._textures(data, dict(start=0, end=len(data)-8)))


@pytest.mark.parametrize('tile_fmt', [0, 2, 3, 4])
def test_explicit_lookup_mode_overrides_eight_bit_tile_format(tile_fmt):
    data = bytearray(commands(tile_fmt, 1, 2))
    struct.pack_into('>I', data, 4*8+4, 0x071ff400)  # 512 16-bit words supply 1024 bytes.
    struct.pack_into('>I', data, 12*8+4, 0x073fc000)  # Load all 256 palette entries.
    items = list(display_lists._textures(bytes(data), dict(start=0, end=len(data)-8)))
    assert items and (items[0]['fmt'], items[0]['bytes']) == ('ci8', 1024)
    assert items[0]['palette_entries'] == 256
