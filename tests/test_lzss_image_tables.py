"""Synthetic image tables: ring-LZSS streams listed by 20-byte records that share one base."""
import struct

from decompassets.n64 import lzss_image_tables


def packed(width, height):
    """A literal then copies of it: LZSS with flag 1 for a literal, 0 for (ring position, length)."""
    total = width*height
    out, position, done = bytearray([0x01, 7]), 0xfee, 1
    bits = 1
    while done < total:
        count = min(18, total-done)
        if count < 3:
            raise AssertionError('choose sizes that end on a whole copy')
        if bits == 8:
            out.append(0)
            bits = 0
        out.extend((position & 255, (position >> 4) & 0xf0 | count-3))
        done += count
        bits += 1
    return bytes(out)


def image(count=10):
    streams = [packed(8, 8)]*count
    table_size = count*20
    records, data = bytearray(), bytearray()
    for stream in streams:
        records += struct.pack('>IIIIBBH', 17, table_size+len(data), len(stream), 64, 8, 8, 0)
        data += stream+bytes(len(stream) % 2)
    return bytes(records+data), streams


def test_every_record_is_claimed_when_it_decodes_exactly():
    rom, streams = image()
    rows = lzss_image_tables.regions(rom)
    assert sorted(r['size'] for r in rows if r['kind'] == 'compressed') == [len(streams[0])]*10
    assert [r['size'] for r in rows if r['kind'] == 'data'] == [200]
    assert sum(r['size'] for r in rows) == len(rom)


def test_refuses_streams_that_do_not_decode_and_short_runs():
    rom, _ = image()
    broken = bytearray(rom)
    broken[200:] = bytes(len(rom)-200)
    assert not lzss_image_tables.regions(bytes(broken))
    assert not lzss_image_tables.regions(image(7)[0])
