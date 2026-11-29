import hashlib
import struct

import pytest

from decompassets.formats import AssetError
from decompassets.n64 import runtime_burp_models, runtime_ring12_models


def scene():
    points = [(1, 2, 3), (20, 2, 3), (1, 30, 3), (1, 2, 40), (20, 30, 40)]
    vertices = b''.join(struct.pack('>3hH2h4B', *p, 0, 0, 0, 255, 255, 255, 255) for p in points)
    data = bytes(0x40) + vertices
    # Literal groups followed by the codec's zero-pair terminator.
    packed = bytearray()
    for at in range(0, len(data), 8):
        chunk = data[at:at+8]
        packed.append((1 << len(chunk))-1)
        packed.extend(chunk)
    if len(data) % 8 == 0:
        packed.extend(b'\0\0\0')
    else:
        packed.extend(b'\0\0')
    ram = bytearray(0x800)
    ram[0x340:0x390] = vertices
    struct.pack_into('>12I', ram, 0x200, 0xbc000c06, 0x300,
        0x06000000, 0x80000280, 0x06000000, 0x80000280, 0xb8000000, 0, 0, 0, 0, 0)
    struct.pack_into('>8I', ram, 0x280, 0x0400144f, 0x03000040,
        0xb1000204, 0x00000608, 0xb1000406, 0x00020806, 0xb8000000, 0)
    return data, bytes(packed), bytes(ram)


def test_repeated_task_calls_and_backed_mesh(monkeypatch):
    data, packed, ram = scene()
    monkeypatch.setattr(runtime_burp_models.runtime_direct_models, '_tasks', lambda _: [0x200])
    observed = runtime_burp_models.observations([ram])
    assert len(observed) == 2
    meshes = runtime_ring12_models.meshes(data, observed)
    assert len(meshes) == 1 and meshes[0]['triangles'] == 4
    asset = dict(offset=0, size=len(packed), digest=hashlib.sha256(packed).hexdigest(), meshes=meshes,
                 label='Runtime-backed compressed meshes', preview_settings=dict(source='rom', offset=0))
    result = runtime_ring12_models.preview(packed, asset, {})
    assert len(result['vertices']) == 5 and result['triangles'] == 4
    changed = bytearray(packed); changed[3] ^= 1
    with pytest.raises(AssetError):
        runtime_ring12_models.preview(changed, asset, {})
    assert runtime_ring12_models.meshes(data[:-1] + b'\0', observed) == []
    meshes[0]['commands'] = '0400144f80000040' + '0600000000000000'
    with pytest.raises(AssetError):
        runtime_ring12_models.preview(packed, asset, {})


def test_packed_scan_registers_and_previews_mesh(monkeypatch):
    from decompassets.n64 import ring12_graphics, runtime_packed_graphics

    _, packed, ram = scene()
    image = bytes(0x1000) + packed
    monkeypatch.setattr(runtime_burp_models.runtime_direct_models, '_tasks', lambda _: [0x200])
    monkeypatch.setattr(ring12_graphics, 'descriptors', lambda image, check: [(0x1000, len(image))])
    assets = runtime_packed_graphics.regions(image, [ram])
    asset = next(item for item in assets if item['layout'] == runtime_ring12_models.LAYOUT)
    assert asset['offset'] == 0x1000 and asset['triangles'] == 4
    assert runtime_ring12_models.preview(image, asset, {})['triangles'] == 4
