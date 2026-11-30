"""Runtime-backed scene models reject changed or uncorroborated sources."""
import hashlib
import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_chunked_scene_models as scene

from .test_chunked_scene_models import directory
from .test_runtime_packed_frame_groups import fixture as group_fixture


def fixture(monkeypatch):
    vertex = struct.Struct('>3hH2h4B')
    commands = struct.pack('>6I', 0x04000c2f, 0, 0xbf000000, 0x00000204, 0xb8000000, 0)
    reloc = struct.pack('>5I', 12, 1, 4, 2, 0)+bytes(4)
    group = directory([commands, reloc])
    members, samples = [], []
    for k in range(3):
        points = b''.join(vertex.pack(k*100+i, i*3, i*7, 0, 0, 0, 255, 255, 255, 255) for i in range(16))
        samples.append(points)
        members.append(directory([bytes(8), bytes(8), bytes(8), group, struct.pack('>II', 16, 16)+points]))
    raw = bytearray(directory([directory(members), directory([bytes(8)])]))
    image = b'RNC\x81'+bytes(1020)
    chunks = [(100+i*10, 10) for i in range((len(raw)+511)//512)]
    block = dict(size=len(raw), end=len(image), chunks=chunks, chunk_bytes=512)
    monkeypatch.setattr(scene.runtime_variable_rnc_textures, 'layout', lambda *_: block)
    monkeypatch.setattr(scene.rnc, 'unpack_chunked',
                        lambda _image, _block, start=0, end=None, **_kwargs: bytes(raw[start:end]))
    return image, raw, samples


def test_regions_require_three_distinct_captured_vertex_runs(monkeypatch):
    image, raw, samples = fixture(monkeypatch)
    assert scene.regions(image, [samples[0]+samples[1]]) == []
    assets = scene.regions(image, [b''.join(samples)])
    assert sum(len(asset['meshes']) for asset in assets) == 3
    for asset in assets:
        for slot in range(len(asset['meshes'])):
            result = scene.preview(image, asset, {'mesh': slot})
            assert result['media'] == 'model' and result['triangles'] == 1
            assert not result['materials'] and 'not reconstructed' in result['note']


def test_preview_rejects_changed_source_and_malformed_metadata(monkeypatch):
    image, raw, samples = fixture(monkeypatch)
    asset = scene.regions(image, [b''.join(samples)])[0]
    changed = bytearray(image)
    changed[-1] ^= 1
    with pytest.raises(formats.AssetError):
        scene.preview(bytes(changed), asset, {'mesh': 0})
    item = asset['meshes'][0]
    raw[item['member_offset']+item['member_size']-1] ^= 1
    with pytest.raises(formats.AssetError):
        scene.preview(image, asset, {'mesh': 0})
    item['member_offset'] = -1
    with pytest.raises(formats.AssetError):
        scene.preview(image, asset, {'mesh': 0})


def test_captured_pose_requires_unique_ordered_topology():
    faces = [(0, 1, 2), (3, 4, 5)]
    models = [dict(index=1, vertices=list(range(6)), faces=faces)]
    mesh = dict(vertices=6, faces=faces, data='abcd')
    captured = dict(offset=0, meshes=[mesh], label='Captured', preview_settings={})
    assert len(scene._poses([captured], models)[1]) == 1
    models.append(dict(index=2, vertices=list(range(6)), faces=faces))
    assert not scene._poses([captured], models)
    models.pop()
    mesh['faces'] = list(reversed(faces))
    assert not scene._poses([captured], models)


def test_pose_preview_keeps_material_topology_and_rejects_mismatch(monkeypatch):
    image, _raw, samples = fixture(monkeypatch)
    assets = scene.regions(image, [b''.join(samples)])
    asset = assets[0]
    normal = scene.preview(image, asset, {'mesh': 0})
    pose = dict(vertices=[(1, 2, 3)] * len(normal['vertices']), surfaces=normal['surfaces'])
    asset['meshes'][0]['pose'] = {}
    monkeypatch.setattr(scene.runtime_f3dlx_packed_frames, 'preview', lambda *_args: pose)
    result = scene.preview(image, asset, {'mesh': 0})
    assert result['vertices'] == pose['vertices']
    assert result['surfaces'] == normal['surfaces']
    assert 'captured at runtime' in result['note']
    pose['surfaces'] = [dict(indices=[0, 2, 1])]
    with pytest.raises(formats.AssetError):
        scene.preview(image, asset, {'mesh': 0})


def test_frame_group_preview_revalidates_source_and_emits_vertex_frames(monkeypatch):
    image, _raw, samples = fixture(monkeypatch)
    asset = scene.regions(image, [b''.join(samples)])[0]
    normal = scene.preview(image, asset, {'mesh': 0})
    table, _, _, total, table_end, _ = group_fixture()
    image = bytearray(image+bytes(3072))
    header, unique, count = 3500, 16, len(normal['vertices'])
    start = header-total*unique*6
    image[start:header] = bytes(i % 256 for i in range(header-start))
    struct.pack_into('>IH', image, header, count, unique)
    struct.pack_into(f'>{count}H', image, header+6, *range(count))
    image = bytes(image)
    asset['digest'] = hashlib.sha256(image[:asset['stream_size']]).hexdigest()
    block = dict(end=asset['stream_size'], group=True)
    original_unpack = scene.rnc.unpack_chunked
    monkeypatch.setattr(scene.rnc, 'chunked', lambda *_args, **_kwargs: block)
    monkeypatch.setattr(scene.rnc, 'unpack_chunked',
                        lambda data, selected, *args, **kwargs: table if selected.get('group')
                        else original_unpack(data, selected, *args, **kwargs))
    monkeypatch.setattr(scene.runtime_f3dlx_packed_frames, 'preview', lambda *_args: normal)
    pose = dict(meshes=[dict(source_header=header)])
    group = dict(stream=0, stream_size=asset['stream_size'], digest=asset['digest'], table=2,
                 table_end=table_end, count=total, pose=pose,
                 frames_digest=hashlib.sha256(image[start:header+6+2*count]).hexdigest())
    asset['meshes'][0].update(frame_group=group, group_index=2)
    result = scene.preview(image, asset, {'mesh': 0})
    assert result['animation']['frames'] == 4
    assert len(result['animation']['vertex_frames']) == 4
    assert result['vertices'][0] == [image[start+8*unique*6+k*2]-128 for k in range(3)]
    changed = bytearray(image)
    changed[start+10*unique*6] ^= 1
    with pytest.raises(formats.AssetError):
        scene.preview(bytes(changed), asset, {'mesh': 0})
