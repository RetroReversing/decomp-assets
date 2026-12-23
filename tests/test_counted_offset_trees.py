import struct

from decompassets.n64 import counted_offset_trees as trees


def table(members):
    count = len(members)
    offset = (8+4*count+7) & ~7
    offsets = [offset]
    for member in members:
        offset += len(member)
        offsets.append(offset)
    head = struct.pack(f'>I{count+1}I', count, *offsets)
    return head.ljust(offsets[0], b'\0')+b''.join(members)


def image(body, at=0x40):
    return bytes(at)+body+bytes(64)


def test_nested_tables_give_exact_members():
    child = table([b'a'*24, b'', b'b'*16])
    body = table([child]+[bytes([n+1])*600 for n in range(8)])
    found = trees.regions(image(body))
    tables = [r for r in found if r['kind'] == 'data']
    assert [t['offset'] for t in tables][0] == 0x40 and len(tables) == 2
    files = {r['archive_path']: (r['offset'], r['size']) for r in found if r['kind'] == 'archive file'}
    assert files['0x40/1'][1] == 600
    assert files['0x40/0/0'][1] == 24 and files['0x40/0/2'][1] == 16
    assert '0x40/0/1' not in files and '0x40/0' not in files


def test_refuses_short_unaligned_and_falling_tables():
    assert not trees.regions(image(table([b'x'*1000]*3)))  # too few entries to trust alone
    good = bytearray(table([b'x'*600]*8))
    falling = bytearray(good)
    falling[12:16] = (4).to_bytes(4, 'big')
    assert not trees.regions(image(bytes(falling)))
    wrong_first = bytearray(good)
    wrong_first[4:8] = (64).to_bytes(4, 'big')
    assert not trees.regions(image(bytes(wrong_first)))
    assert not trees.regions(image(bytes(good[:2000])))  # the end is past the image


def pair_table(members):
    offset = 4+8*len(members)
    head = struct.pack('>I', len(members))
    for member in members:
        head += struct.pack('>II', offset, len(member))
        offset += len(member)
    return head+b''.join(members)


def test_contiguous_offset_size_pairs():
    body = pair_table([b'q'*2000, b'r'*1000, b's'*1500, b't'*16])
    found = trees.regions(image(body))
    assert [r['size'] for r in found if r['kind'] == 'archive file'] == [2000, 1000, 1500, 16]
    broken = bytearray(body)
    broken[12:16] = (40).to_bytes(4, 'big')  # the second file no longer starts where the first ends
    assert not trees.regions(image(bytes(broken)))
