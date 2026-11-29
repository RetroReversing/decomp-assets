import struct

import pytest

from decompassets import formats
from decompassets.n64 import preview as n64_preview
from decompassets.n64 import runtime_ring12_local_models as models


def _record(raw):
    packed = b''.join(bytes([(1 << len(raw[i:i+8]))-1])+raw[i:i+8] for i in range(0, len(raw), 8))
    packed += bytes(-len(packed) % 8)
    return struct.pack('>HHI', len(raw)//8+1, len(packed)//8, 0)+packed


def _sample():
    vertices = b''.join(struct.pack('>4h', i*3, i*i, (i%3)*5, 0) for i in range(10))
    polygons = bytearray()
    for i in range(10):
        row = bytearray(24)
        struct.pack_into('>I', row, 8, 0x1234)
        struct.pack_into('>3H', row, 18, i, (i+1)%10, (i+2)%10)
        polygons.extend(row)
    image = bytearray(0x1000)
    vertex_record, polygon_record = _record(vertices), _record(polygons)
    image[0x100:0x100+len(vertex_record)] = vertex_record
    image[0x400:0x400+len(polygon_record)] = polygon_record
    ram = bytearray(0x1000)
    struct.pack_into('>IIIHH', ram, 0x104, 0x80000200, 0x80000300, 0x80000400, 10, 10)
    ram[0x200:0x200+len(vertices)] = vertices
    ram[0x400:0x400+len(polygons)] = polygons
    for i in range(10):
        struct.pack_into('>I', ram, 0x400+i*24+8, 0x80000abc)
    return image, ram


def test_captured_records_preview_and_stale_data():
    image, ram = _sample()
    assets = models.regions(bytes(image), [bytes(ram)])
    assert len(assets) == 1
    assert assets[0]['vertices'] == assets[0]['triangles'] == 10
    preview = models.preview(bytes(image), assets[0], {})
    assert preview['media'] == 'model'
    assert len(preview['vertices']) == 10
    assert preview['triangles'] == 10
    assert n64_preview(bytes(image), assets[0], {})['triangles'] == 10
    assert 'placement' in preview['note']
    for field in ('vertex_offset', 'polygon_offset'):
        changed = bytearray(image)
        changed[assets[0][field]+10] ^= 1
        with pytest.raises(formats.AssetError):
            models.preview(bytes(changed), assets[0], {})


def test_ambiguous_or_changed_data_is_not_a_model():
    image, ram = _sample()
    copy = _record(bytes(ram[0x200:0x200+80]))
    image[0x800:0x800+len(copy)] = copy
    assert models.regions(bytes(image), [bytes(ram)]) == []
    image, ram = _sample()
    ram[0x400+18:0x400+20] = b'\xff\xff'
    assert models.regions(bytes(image), [bytes(ram)]) == []


def test_cancellation_is_observed():
    image, ram = _sample()
    def stop():
        raise InterruptedError()
    with pytest.raises(InterruptedError):
        models.regions(bytes(image), [bytes(ram)], check=stop)


def test_forged_resource_bounds_and_pointer_changes():
    image, ram = _sample()
    asset = models.regions(bytes(image), [bytes(ram)])[0]
    for changes in ({'vertex_count': 65535}, {'polygon_offset': len(image)},
                    {'vertex_size': len(image)}):
        with pytest.raises(formats.AssetError):
            models.preview(bytes(image), dict(asset, **changes), {})
    # Pointer relocation is permitted; changing any other polygon byte is not.
    ram[0x400+12] ^= 1
    assert models.regions(bytes(image), [bytes(ram)]) == []
