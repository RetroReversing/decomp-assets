import struct

from decompassets.n64 import page_lists


def image(lengths, at=0x100):
    data = bytearray(96 * 0x10000)
    for first, count in lengths:
        data[at:at+4*count] = struct.pack(f'>{count}I', *((first+k)*0x10000 for k in range(count)))
        at += 4*count+4
    return data


def test_pages_named_by_long_consecutive_lists_are_files():
    found = page_lists.regions(image([(8, 16), (24, 16), (40, 16), (56, 16), (80, 4)]))
    assert [r['offset'] // 0x10000 for r in found] == [*range(8, 72), *range(80, 84)]
    assert found[0]['size'] == 0x10000 and found[0]['confidence'] == 'tentative'


def test_a_few_round_numbers_are_not_a_page_list():
    assert page_lists.regions(image([(8, 16), (24, 16), (40, 16), (80, 4)])) == []
    assert page_lists.regions(image([(8, 4)] * 20)) == []
    assert page_lists.regions(bytes(0x20000)) == []


def test_pages_of_the_program_and_of_other_assets_are_left_alone():
    found = page_lists.regions(image([(1, 16), (24, 16), (40, 16), (56, 16)], at=0x10100),
                               known=[dict(offset=0x190000, size=8)])
    pages = {r['offset'] // 0x10000 for r in found}
    assert 1 not in pages and 2 in pages  # the lists themselves are in page 1
    assert 0x19 not in pages and 0x1a in pages
