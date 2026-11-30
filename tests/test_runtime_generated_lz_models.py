import struct

import pytest

from decompassets.formats import AssetError
from decompassets.n64 import runtime_generated_lz_models as models
from decompassets.n64 import runtime_lsb_lz


def literal_stream(raw, distance_bits=10, length_bits=5):
    # The window size determines the seeded literals before flag + literal bytes.
    seed = (1 << distance_bits) + 1
    bits = []
    for value in raw[seed:]:
        bits.append(0)
        bits.extend((value >> i) & 1 for i in range(8))
    packed = bytearray((len(bits) + 7) // 8)
    for i, bit in enumerate(bits):
        packed[i // 8] |= bit << (i % 8)
    return struct.pack('>IHH', len(raw), distance_bits, length_bits) + raw[:seed] + packed


def scene(distance_bits=10, length_bits=5):
    positions = [(100, 200, 300), (130, 200, 300), (130, 230, 320), (100, 230, 310), (115, 215, 340)]
    verts = [struct.pack('>3hH2h4B', *p, 0, 0, 0, 255, 255, 255, 255) for p in positions]
    raw = bytearray(66000)
    raw[2000:2030] = b''.join(v[:6] for v in verts)
    packed = literal_stream(raw, distance_bits, length_bits)
    ram = bytearray(4096)
    ram[0x300:0x350] = b''.join(verts)
    # Root invokes one reusable list twice; its return address distinguishes visits.
    struct.pack_into('>8I', ram, 0x100, 0xde000000, 0x200, 0xde000000, 0x200, 0xdf000000, 0, 0, 0)
    struct.pack_into('>10I', ram, 0x200, 0x0100500a, 0x300,
                     0x06000204, 0x00000406, 0x06000608, 0x00000802, 0xdf000000, 0, 0, 0)
    task = bytearray(64)
    struct.pack_into('>I', task, 0, 1)
    struct.pack_into('>I', task, 48, 0x100)
    return packed, bytes(ram), bytes(task)


@pytest.mark.parametrize(('distance_bits', 'length_bits'), [(10, 5), (9, 4)])
def test_large_stream_and_task_backed_generated_mesh(distance_bits, length_bits):
    image, ram, task = scene(distance_bits, length_bits)
    assert runtime_lsb_lz.decode(image) is None
    assert runtime_lsb_lz.decode(image, max_output=1024*1024)[0] == bytes(bytearray(2000) + bytearray().join(
        ram[0x300+i*16:0x306+i*16] for i in range(5)) + bytearray(66000-2030))
    assets = models.regions(image, [(ram, task)])
    assert len(assets) == 1
    assert assets[0]['triangles'] == 8
    rendered = models.preview(image, assets[0], {})
    assert rendered['triangles'] == 8 and len(rendered['vertices']) == 5
    assert 'transforms' in rendered['note']
    changed = bytearray(image); changed[10] ^= 1
    with pytest.raises(AssetError):
        models.preview(changed, assets[0], {})


def test_reject_unbacked_positions_and_invalid_captured_faces():
    image, ram, task = scene()
    altered = bytearray(ram)
    altered[0x300:0x350] = bytes(80)
    assert models.regions(image, [(bytes(altered), task)]) == []
    asset = models.regions(image, [(ram, task)])[0]
    asset['meshes'][0]['faces'][0][0] = 999
    with pytest.raises(AssetError):
        models.preview(image, asset, {})


def test_cached_segment_pointer_resolves_through_task_segment():
    _, ram, task = scene()
    ram, task = bytearray(ram), bytearray(task)
    struct.pack_into('>6I', ram, 0x80, 0xdb060004, 0x80000300, 0xde000000, 0x200, 0xdf000000, 0)
    struct.pack_into('>I', ram, 0x204, 0x81000000)
    struct.pack_into('>I', task, 48, 0x80)
    groups = models._batches(bytes(ram), bytes(task), lambda: None)
    assert sum(map(len, groups)) == 4
    assert groups[0][0][0] == ram[0x300:0x310]
