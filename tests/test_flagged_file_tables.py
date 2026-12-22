"""Synthetic (flag | start, end) file tables."""

import struct

from decompassets.n64 import flagged_file_tables


def _image(count, header_error=0):
    image = bytearray(0x1000 + count * 64)
    for number in range(count):
        start, end = 0x1000 + number * 64, 0x1000 + (number + 1) * 64
        packed = number % 2 == 0
        struct.pack_into('>II', image, 0x100 + number * 8, start | 0x80000000 if packed else start, end)
        struct.pack_into('>I', image, start, end - start - header_error)
    return image


def test_table_names_compressed_and_stored_files():
    items = flagged_file_tables.regions(_image(20))
    assert items[0]['offset'] == 0x100 and items[0]['size'] == 160
    assert [item['kind'] for item in items[1:5]] == ['compressed', 'archive file', 'compressed', 'archive file']
    assert items[-1]['offset'] + items[-1]['size'] == 0x1000 + 20 * 64


def test_short_tables_and_wrong_size_words_are_refused():
    assert flagged_file_tables.regions(_image(12)) == []
    assert flagged_file_tables.regions(_image(20, header_error=8)) == []
