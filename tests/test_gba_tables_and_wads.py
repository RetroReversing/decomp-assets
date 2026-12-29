import random
import struct

from decompassets import doom_wad, gba
from decompassets.gba import picture_tables, sample_tables

ROM = 0x08000000


def wad(lumps, *, magic=b'PWAD'):
    body, entries, at = b'', b'', doom_wad.HEADER
    for name, data in lumps:
        entries += struct.pack('<II8s', at if data else 0, len(data), name)
        body += data
        at += len(data)
    return magic+struct.pack('<II', len(lumps), at)+body+entries


def test_a_wad_is_split_into_its_lumps():
    image = bytes(64)+wad([(b'MAP01', b''), (b'THINGS', bytes(20)), (b'LINEDEFS', bytes(28)), (b'SKY', bytes(8))])
    found = doom_wad.regions(image)
    assert [(r['offset'], r['size'], r['kind']) for r in found] == [
        (64, 12, 'container'), (76, 20, 'object placements'), (96, 28, 'world grid'), (124, 8, 'archive file'),
        (132, 64, 'container')]
    assert all(r['confidence'] == 'validated' for r in found)


def test_a_wad_whose_directory_disagrees_is_left_alone():
    good = wad([(b'THINGS', bytes(20)), (b'NODES', bytes(28))])
    directory = struct.unpack_from('<I', good, 8)[0]
    overlapping = bytearray(good)
    struct.pack_into('<I', overlapping, directory+16, doom_wad.HEADER+4)
    past = bytearray(good)
    struct.pack_into('<I', past, directory+4, 4000)
    name = bytearray(good)
    name[directory+8] = 1
    for broken in (overlapping, past, name, good[:-4]):
        assert doom_wad.regions(bytes(broken)) == []


def tone(size, seed):
    """Signed samples that move a little at a time, as sound does."""
    rng, level, out = random.Random(seed), 0, bytearray()
    for _ in range(size):
        level = max(-100, min(100, level+rng.randint(-6, 6)))
        out.append(level & 255)
    return bytes(out)


def sample_image(sizes, *, gap=0, noise=False):
    data, at, records = b'', 0x1000, []
    rng = random.Random(7)
    for n, size in enumerate(sizes):
        records.append((ROM+at, size, 1, 0))
        data += (bytes(rng.randrange(256) for _ in range(size)) if noise else tone(size, n))+bytes(gap)
        at += size+gap
    image = bytearray(0x1000)+data+bytes(64)
    for n, record in enumerate(records):
        struct.pack_into('<4I', image, 0x100+n*16, *record)
    return bytes(image)


def test_samples_that_lie_end_to_end_as_their_table_says():
    found = sample_tables.regions(sample_image([400, 800, 600, 1200, 500, 900, 700, 300]))
    samples = [r for r in found if r['kind'] == 'audio']
    assert [r['size'] for r in samples] == [400, 800, 600, 1200, 500, 900, 700, 300]
    assert all(r['confidence'] == 'validated' for r in samples)
    assert [r['size'] for r in found if r['layout'] == sample_tables.TABLE] == [8*16]
    preview = gba.preview(sample_image([400]*8), samples[0], {})
    assert preview['media'] == 'audio'


def test_a_table_that_does_not_tile_or_points_at_noise_is_no_sample_table():
    assert sample_tables.regions(sample_image([400]*8, gap=4)) == []
    assert sample_tables.regions(sample_image([400]*8, noise=True)) == []
    assert sample_tables.regions(sample_image([400]*7)) == []


def test_samples_listed_with_frame_counts():
    frame, counts = 184, [6+n % 5 for n in range(20)]
    data, at, records = b'', 0x1000, []
    for n, count in enumerate(counts):
        records.append((ROM+at, count, 0, 0x80))
        data += tone(count*frame-4, n)+bytes(4)
        at += count*frame
    image = bytearray(0x1000)+data+bytes(4096)
    for n, record in enumerate(records):
        struct.pack_into('<4I', image, 0x100+n*16, *record)
    samples = [r for r in sample_tables.regions(bytes(image)) if r['kind'] == 'audio']
    assert [r['size'] for r in samples] == [c*frame for c in counts]
    assert all(r['confidence'] == 'tentative' for r in samples)


def picture(width, height, seed):
    """A bitmap of soft shapes: each pixel close to the one above, far from distant ones."""
    rng = random.Random(seed)
    columns = [rng.randrange(32) for _ in range(width)]
    out = bytearray()
    for y in range(height):
        columns = [max(0, min(31, c+rng.choice((-1, 0, 0, 0, 1)))) for c in columns]
        out += b''.join(struct.pack('<H', c | c << 5 | (31-c) << 10) for c in columns)
    return bytes(out)


def table_image(pictures, *, step=4):
    size = len(pictures[0])
    image = bytearray(0x1000)+b''.join(pictures)
    for n in range(len(pictures)):
        struct.pack_into('<I', image, 0x100+n*step, ROM+0x1000+n*size)
    return bytes(image)


def test_bitmaps_a_pointer_table_lists():
    image = table_image([picture(170, 130, n) for n in range(5)], step=8)
    found = picture_tables.regions(image)
    assert [(r['offset'], r['width'], r['size']) for r in found] == [(0x1000+n*44200, 170, 44200) for n in range(5)]
    assert gba.preview(image, found[0], {})['details']['width'] == 170


def test_two_screens_are_enough_but_noise_and_short_runs_are_not():
    assert len(picture_tables.regions(table_image([picture(240, 160, n) for n in range(2)]))) == 2
    assert picture_tables.regions(table_image([picture(170, 130, n) for n in range(3)])) == []
    rng = random.Random(3)
    noise = [bytes(rng.randrange(256) for _ in range(44200)) for _ in range(5)]
    assert picture_tables.regions(table_image(noise)) == []
