import struct

import pytest

from decompassets import formats
from decompassets.n64 import edl_v11_points, eurocom


def pack():
    data = bytearray(12 + 3 * 24)
    data[:4] = b'v1.1'
    for i in range(3):
        entry = 12 + i * 24
        start = len(data)
        for vertex in ((-10, 20, 30), (40, -50, 60), (70, 80, -90)):
            data.extend(struct.pack('>3h4x', *vertex))
        end = len(data)
        data.extend(b'\x02\0\0\0\0\0\0')
        struct.pack_into('>II', data, entry + 12, start - entry - 12, end - entry - 16)
    struct.pack_into('>I', data, 8, len(data))
    return data


def rom(data):
    return struct.pack('>4sII', b'EDL\x80', len(data) + 12, len(data)) + data


def test_bounded_parts_preview_real_positions_without_invented_faces():
    data = pack()
    image = rom(data)
    asset, = edl_v11_points.regions(image, {0: (0, len(image), len(data))}, lambda: None)
    assert len(asset['meshes']) == 3
    result = eurocom.preview(image, asset, {'mesh': 1})
    assert result['vertices'] == [(-10, 20, 30), (40, -50, 60), (70, 80, -90)]
    assert result['points'] == [0, 1, 2] and result['triangles'] == 0 and not result['surfaces']
    assert 'points only' in result['note']
    changed = bytearray(data)
    struct.pack_into('>I', changed, 28, 0xffffffff)
    with pytest.raises(formats.AssetError):
        eurocom.preview(rom(changed), asset, {'mesh': 1})


@pytest.mark.parametrize('mutation', ['version', 'length', 'pointer', 'overlap', 'command', 'identical'])
def test_rejects_incomplete_or_unproven_arrays(mutation):
    data = pack()
    if mutation == 'version':
        data[0] = 0
    elif mutation == 'length':
        data.pop()
    elif mutation == 'pointer':
        struct.pack_into('>I', data, 24, 0xffffffff)
    elif mutation == 'overlap':
        struct.pack_into('>I', data, 48, 0)
    elif mutation == 'command':
        data[12 + 3 * 24 + 30] = 0xff
    else:
        data[12 + 3 * 24:12 + 3 * 24 + 30] = bytes(30)
    assert not edl_v11_points.meshes(data)
