"""Runtime-backed scene models reject changed or uncorroborated sources."""
import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_chunked_scene_models as scene

from .test_chunked_scene_models import directory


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
