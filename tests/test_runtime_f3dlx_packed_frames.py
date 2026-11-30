import copy
import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_f3dlx_packed_frames as packed


def fixture():
    count = 20
    a, b, vertices = bytearray(), bytearray(), bytearray()
    for i in range(count):
        left = (100+i, 120+i, 150-i)
        right = (120+i, 130+i, 138-i)
        a += bytes((left[0], 7, left[1], 8, left[2], 9))
        b += bytes((right[0], 3, right[1], 4, right[2], 5))
        xyz = [(left[k]*3+right[k])//4-128+(18 if k == 1 else 0) for k in range(3)]
        vertices += struct.pack('>hhhHhhBBBB', *xyz, 0, 0, 0, 255, 255, 255, 255)
    header = struct.pack('>IH', count, count)+struct.pack(f'>{count}H', *range(count))
    faces = [(0, i, i+1) for i in range(1, count-1)]
    return bytes(b'\xff'*64+a+b+header), bytes(vertices), faces


def test_interpolated_frames_support_preview_and_reject_changed_source(monkeypatch):
    image, vertices, faces = fixture()
    monkeypatch.setattr(packed, 'observations', lambda *args: [(vertices, faces), (vertices, faces)])
    assets = packed.regions(image, [b''])
    assert len(assets) == 1
    asset = assets[0]
    result = packed.preview(image, asset, {})
    assert result['triangles'] == 18
    assert len(result['vertices']) == 20
    changed = bytearray(image)
    changed[asset['offset']] ^= 1
    with pytest.raises(formats.AssetError):
        packed.preview(bytes(changed), asset, {})
    broken = copy.deepcopy(asset)
    broken['meshes'][0]['faces'][0] = (21, 1, 2)
    with pytest.raises(formats.AssetError):
        packed.preview(image, broken, {})


def test_unrelated_vertices_and_bad_indices_do_not_match(monkeypatch):
    image, vertices, faces = fixture()
    changed = bytearray(vertices)
    struct.pack_into('>h', changed, 16*10, 900)
    monkeypatch.setattr(packed, 'observations', lambda *args: [(bytes(changed), faces)])
    assert not packed.regions(image, [b''])
    changed_image = bytearray(image)
    struct.pack_into('>H', changed_image, len(changed_image)-2, 20)
    monkeypatch.setattr(packed, 'observations', lambda *args: [(vertices, faces)])
    assert not packed.regions(bytes(changed_image), [b''])


def test_texture_coordinate_edits_keep_geometry_but_position_edits_do_not(monkeypatch):
    _, vertices, _ = fixture()
    ram = bytearray(1024)
    ram[:4] = b'\0\0\0\1'
    ram[0x200:0x200+len(vertices)] = vertices
    load = 0x04000000 | (20 << 10) | (20*16-1)
    triangles = b''.join(struct.pack('>II', 0xbf000000, (0 << 16) | (2*i << 8) | (2*(i+1)))
                         for i in range(1, 19))
    monkeypatch.setattr(packed.runtime_task_textures, '_task_info', lambda _ram, at: (64, 1) if at == 0 else None)
    def trace(modify):
        return struct.pack('>IIII', load, 0x80000200, modify, 0x00100020)+triangles
    monkeypatch.setattr(packed.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: trace(0xb2140000))
    result = packed.observations([ram])
    assert len(result) == 1 and len(result[0][1]) == 18
    monkeypatch.setattr(packed.runtime_task_textures, '_trace_f3dex1', lambda *_args, **_kwargs: trace(0xb2180000))
    assert packed.observations([ram]) == []


def test_multiple_poses_keep_their_own_frame_evidence(monkeypatch):
    image, vertices, faces = fixture()
    second = bytearray(vertices)
    for i in range(20):
        y = struct.unpack_from('>h', second, 16*i+2)[0]
        struct.pack_into('>h', second, 16*i+2, y+1)
    monkeypatch.setattr(packed, 'observations', lambda *args: [(vertices, faces), (bytes(second), faces)])
    asset, = packed.regions(image, [b''])
    assert len(asset['meshes']) == 2
    assert all(packed.preview(image, asset, {'mesh': i})['triangles'] == 18 for i in range(2))
    asset['meshes'][1]['frames'] = [0, 2]
    with pytest.raises(formats.AssetError):
        packed.preview(image, asset, {'mesh': 1})
