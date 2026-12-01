"""Packed animation records must have bounded tracks and inspectable keyframes."""
import struct

from decompassets import n64
from decompassets.n64 import mainfs_animation

from .test_mainfs import filesystem, lz


def animation():
    data = bytearray(62)
    data[:4] = b'MTNX'
    struct.pack_into('>HHIII', data, 8, 1, 60, 28, 30, 34)
    struct.pack_into('>I', data, 24, 46)
    struct.pack_into('>H', data, 30, 3)
    struct.pack_into('>3f', data, 34, 1.5, 2.0, 3.0)
    data[46] = 0x17
    data[47] = 0x45
    data[55] = 4
    struct.pack_into('>HHH', data, 56, 0, 0, 1)
    return bytes(data)


def test_packed_animation_is_discovered_and_metadata_previewed():
    raw = animation()
    image = bytes(0x40) + filesystem([[(1, raw, lz(raw))], []]) + bytes(8)
    asset = next(a for a in n64.regions(image) if a.get('layout') == mainfs_animation.LAYOUT)
    result = n64.preview(image, asset, {})
    assert (asset['kind'], asset['frames'], asset['tracks']) == ('animation', 60, 1)
    assert result['media'] == 'metadata'
    assert 'Object index 4' in result['fields']['Track 1']
    assert '3 = 1.5' in result['fields']['Track 1']
    assert 'without a model association' in result['note']


def test_rejects_truncated_out_of_range_and_nonfinite_records():
    data = bytearray(animation())
    assert mainfs_animation.parse(data[:-1]) is None
    struct.pack_into('>I', data, 24, len(data))
    assert mainfs_animation.parse(data) is None
    data = bytearray(animation())
    struct.pack_into('>f', data, 34, float('nan'))
    assert mainfs_animation.parse(data) is None
    data = bytearray(animation())
    data[47] = 0xff
    assert mainfs_animation.parse(data) is None
