"""Resident float meshes require original descriptors, vertices and polygon records."""
import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_float_models as model


def fixture():
    image = bytearray(0x1800)
    points = [(0.,0.,0.), (10.,0.,0.), (0.,10.,0.), (0.,0.,10.)]
    for index, point in enumerate(points):
        struct.pack_into('>3f', image, 0x100+index*12, *point)
    for index, vertices in enumerate(((0,3,6,9), (0,3,3,9), (3,6,9,0))):
        at = 0x200+index*24
        struct.pack_into('>4I4H', image, at, 0x100, 0x12345678+index, 0x10203040, 0x11223344, *vertices)
    struct.pack_into('>12I', image, 0x1100, 7, 0x80002180, 9, 0x800020c0, 4, 5,
                     0x800020e0, len(points)-1, 0x80002000, 0, 2, 0x80002100)
    ram = bytearray(0x4000)
    ram[0x1f00:0x1f00+len(image)] = image
    # The renderer computes a sorting byte in place; the record's remaining
    # fields still have to agree with the original image.
    ram[0x2100] = 0x42
    return bytes(image), bytes(ram)


def test_runtime_float_mesh_reaches_console_preview():
    image, ram = fixture()
    asset, = model.regions(image, [ram])
    assert len(asset['meshes']) == 1 and asset['meshes'][0]['vertices'] == 4
    result = n64.preview(image, asset, {})
    assert result['media'] == 'model' and len(result['vertices']) == 4
    assert [surface['indices'] for surface in result['surfaces']] == [
        (0,1,2), (0,2,3), (0,1,3), (1,2,3), (1,3,0)]


def test_model_requires_one_unique_mapping_and_unchanged_geometry():
    image, ram = fixture()
    assert not model.regions(image+image, [ram])
    for offset in (0x2000, 0x2101, 0x3000):
        changed = bytearray(ram)
        changed[offset] ^= 1
        assert not model.regions(image, [changed])
    asset, = model.regions(image, [ram])
    changed = bytearray(image)
    changed[asset['offset']] ^= 1
    with pytest.raises(AssetError, match='changed'):
        model.preview(bytes(changed), asset, {})


def test_model_rejects_bad_indices_nonfinite_points_and_planar_sprites():
    image, ram = fixture()
    for offset, data in ((0x2100+16, b'\x00\x02'), (0x2000, bytes.fromhex('7fc00000'))):
        changed, changed_ram = bytearray(image), bytearray(ram)
        changed[offset-0x1f00:offset-0x1f00+len(data)] = data
        changed_ram[offset:offset+len(data)] = data
        assert not model.regions(bytes(changed), [changed_ram])
    changed = bytearray(image)
    struct.pack_into('>3f', changed, 0x100+3*12, 10., 10., 0.)
    changed_ram = bytearray(ram)
    changed_ram[0x2000:0x2030] = changed[0x100:0x130]
    assert not model.regions(bytes(changed), [changed_ram])


def test_model_scan_honors_cancellation():
    image, ram = fixture()
    def stop():
        raise RuntimeError('Stopped')
    with pytest.raises(RuntimeError, match='Stopped'):
        model.regions(image, [ram], check=stop)
