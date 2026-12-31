"""Synthetic native raw-deflate archive and mapped F3DEX previews."""

import struct
import zlib

from decompassets.n64 import preview, raw_deflate_lists


def _member():
    member = bytearray(0xa0)
    struct.pack_into('>12I', member, 0, 3, 1, 0xa0, 0x60, 0, 0, 0, 48, 0, 0, 0, 0)
    member[48:52] = bytes.fromhex('f801 07c1')
    member[80:96] = bytes([0x01] * 16)
    for i, v in enumerate(((0, 0, 0), (4, 0, 0), (0, 4, 0))):
        struct.pack_into('>3h', member, 0x60 + i * 16, *v)
    commands = (
        (0xfd100000, 0x04000000), (0xe8000000, 0), (0xf5000100, 0x07000000),
        (0xe6000000, 0), (0xf0000000, 0x0703c000), (0xfd500000, 0x04000020), (0xf5500000, 0x07000000),
        (0xe6000000, 0), (0xf3000000, 0x07007000), (0xe7000000, 0), (0xf5400200, 0),
        (0xf2000000, 0x0003c004), (0x04000c3f, 0x03000000), (0xbf000000, 0x00000204), (0xb8000000, 0),
    )
    member.extend(b''.join(struct.pack('>2I', *command) for command in commands))
    return member


def _archive_image(unpacked, image, directory):
    encoder = zlib.compressobj(wbits=-15)
    packed = encoder.compress(unpacked) + encoder.flush()
    packed = packed.ljust((len(packed) + 15) & ~15, b'\0')
    for row in range(4):
        start = len(image)
        image.extend(packed)
        struct.pack_into('>4I', image, directory + row * 16, 0x80102000, 0x400, len(image), start)
    return image


def test_raw_deflate_members_have_local_palette_and_geometry():
    unpacked = bytes.fromhex('aaaa0001 00000010') + bytes(8) + _member()
    image = _archive_image(unpacked, bytearray(0x200), 0x80)
    items = raw_deflate_lists.regions(image)
    assert len(items) == 8
    texture, model = items[:2]
    rendered = preview(image, texture, {})
    assert rendered['media'] == 'image' and rendered['details']['format'] == 'ci4'
    assert (rendered['details']['width'], rendered['details']['height']) == (16, 2)
    rendered = preview(image, model, {})
    assert rendered['surfaces'][0]['indices'] == (0, 1, 2)
    assert rendered['vertices'] == [(0, 0, 0), (4, 0, 0), (0, 4, 0)]
    image[0x80:0x90] = bytes(16)
    assert raw_deflate_lists.regions(image) == []


def test_table_blocks_without_display_lists_are_compressed_regions():
    image = _archive_image(bytes(range(256)) * 2, bytearray(0x200), 0x80)
    items = raw_deflate_lists.regions(image)
    assert [(item['kind'], item['expanded_size']) for item in items] == [('compressed', 512)] * 4
    assert preview(image, items[0], {})['fields']['Decompressed bytes'] == 512
    broken = bytearray(image)
    broken[items[0]['offset']:items[0]['offset'] + 2] = b'\x07\x00'  # an invalid block type
    assert len(raw_deflate_lists.regions(broken)) == 3


def _packed(data):
    encoder = zlib.compressobj(wbits=-15)
    packed = encoder.compress(data) + encoder.flush()
    return packed.ljust((len(packed) + 15) & ~15, b'\0')


def _table_with_first_row(second_word):
    """Four listed blocks, and before them a block listed by a row of its own shape."""
    first = _packed(bytes(range(256)) * 3)
    image = bytearray(0x200) + first
    image = _archive_image(bytes(range(256)) * 2, image, 0x80)
    struct.pack_into('>4I', image, 0x70, 0x80300000, second_word, 0x200 + len(first), 0x200)
    return image


def test_the_first_row_may_hold_a_second_pointer_in_place_of_a_capacity():
    items = raw_deflate_lists.regions(_table_with_first_row(0x80200000))
    assert [(item['offset'], item['expanded_size']) for item in items][0] == (0x200, 768)
    assert len(items) == 5
    # Neither a capacity nor a pointer, and an extent that is no stream.
    assert len(raw_deflate_lists.regions(_table_with_first_row(0x12345678))) == 4
    broken = _table_with_first_row(0x80200000)
    broken[0x200:0x202] = b'\x07\x00'
    assert len(raw_deflate_lists.regions(broken)) == 4


def _screen(width=320, rows=32):
    palette = struct.pack('>16H', 0, 0xffc1, *[0] * 14)
    row = bytearray(width // 2)
    for at in range(0, width // 2, 7):
        row[at:at + 2] = bytes((0x10 + at % 2, 0x01))
    blank = bytes(width // 2)
    return palette + b''.join(bytes(row) if y // 8 % 2 else blank for y in range(rows))


def test_streams_right_after_loaded_data_are_found_and_shown():
    text = b''.join(b'%d,%d;' % (i, i * i) for i in range(400))
    image = bytearray(0x400) + _packed(_screen()) + _packed(text) + bytes(64)
    assert raw_deflate_lists.regions(image) == []
    screen, block = raw_deflate_lists.regions(image, loaded=[0x400])
    assert (screen['layout'], screen['width'], screen['height']) == (raw_deflate_lists.SCREEN, 320, 32)
    assert screen['confidence'] == 'tentative'
    assert preview(image, screen, {})['details']['width'] == 320
    assert (block['kind'], block['expanded_size']) == ('compressed', len(text))
    assert block['offset'] == screen['offset'] + screen['size']


def test_a_picture_of_another_width_is_not_called_a_screen():
    assert raw_deflate_lists._screen(_screen()) == 32
    assert raw_deflate_lists._screen(_screen(width=256, rows=40)) == 0


def test_a_following_stream_needs_zero_alignment():
    texts = (b''.join(b'%d;' % (i * i) for i in range(count)) for count in range(400, 440))
    packed = next(p for p in map(_packed, texts) if not p[-1])
    image = bytearray(0x400) + packed + bytes(64)
    assert len(raw_deflate_lists.regions(image, loaded=[0x400])) == 1
    image[0x400 + len(packed) - 1] = 1
    assert raw_deflate_lists.regions(image, loaded=[0x400]) == []
