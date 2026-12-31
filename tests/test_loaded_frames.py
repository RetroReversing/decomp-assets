"""Synthetic frames copied to RAM by a constant load and listed by the program's pointer table."""

import struct

import pytest

from decompassets.n64 import loaded_frames, preview

VRAM, RAM, ROM, STEP = 0x80000400, 0x80200000, 0x4000, 256
SEGMENT = dict(rom_start=0x1000, rom_end=0x2000, vram=VRAM)
FUNCTION = dict(rom_offset=0x1000, size=32, vram=VRAM)
TILE = ((0xfd180000, 0x04000000), (0xf5180000, 0x07000000), (0xe6000000, 0), (0xf3000000, 0x0703f200),
        (0xe7000000, 0), (0xf5180400, 0), (0xf2000000, 0x0001c01c), (0xb8000000, 0))


def _constant(value):
    return dict(kind='constant', value=value)


def _context(size=3 * STEP, offset=ROM):
    def read(vram, code, **_):
        args = [_constant(offset), _constant(RAM), _constant(size), None]
        return dict(events=[dict(kind='call', args=args)])
    return dict(segments=[SEGMENT], functions=[FUNCTION], read_code=read)


def _image(pointers=3):
    image = bytearray(0x8000)
    struct.pack_into('>I', image, 0x1000, 0x3c050000 | RAM >> 16)
    struct.pack_into(f'>{pointers}I', image, 0x1100, *(RAM + STEP * i for i in range(pointers)))
    for i, command in enumerate(TILE):
        struct.pack_into('>2I', image, 0x1200 + 8 * i, *command)
    for frame in range(3):
        image[ROM + STEP * frame:ROM + STEP * (frame + 1)] = bytes((10 * frame, 20, 30, 255)) * 64
    return image


def test_a_loaded_range_split_by_a_pointer_table_is_an_animation():
    image = _image()
    asset, = loaded_frames.regions(image, context=_context())
    assert (asset['offset'], asset['size'], asset['frames']) == (ROM, 3 * STEP, 3)
    assert (asset['format'], asset['width'], asset['height']) == ('rgba8888', 8, 8)
    assert asset['confidence'] == 'tentative'
    first, last = (preview(image, asset, dict(frame=frame)) for frame in (0, 2))
    assert (first['details']['width'], last['details']['frame']) == (8, 2)
    assert first['data_url'] != last['data_url']


def test_a_table_that_does_not_cover_the_load_is_refused():
    assert loaded_frames.regions(_image(pointers=4), context=_context()) == []
    assert loaded_frames.regions(_image(), context=_context(size=2 * STEP)) == []
    assert loaded_frames.regions(_image(), context=_context(offset=0x7f00)) == []


@pytest.mark.parametrize('second', [None, (0xf5180200, 0x0000c03c)])
def test_the_frame_size_needs_exactly_one_drawn_shape(second):
    image = _image()
    if second is None:
        image[0x1200:0x1240] = bytes(64)
    else:  # the same 256 bytes also drawn 4 pixels wide and 16 high
        tile = list(TILE)
        tile[5], tile[6] = (second[0], 0), (0xf2000000, second[1])
        for i, command in enumerate(tile):
            struct.pack_into('>2I', image, 0x1400 + 8 * i, *command)
    assert loaded_frames.regions(image, context=_context()) == []


def test_without_a_code_reader_nothing_is_claimed():
    assert loaded_frames.regions(_image()) == []
