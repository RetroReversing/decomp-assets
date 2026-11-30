import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_refpack_models as models


def test_runtime_geometry_requires_full_records_and_unchanged_resource(monkeypatch):
    vertices = [struct.pack('>3h', *point) + bytes([i+17])*10 for i, point in enumerate(
        ((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)))]
    group = [tuple(vertices[i] for i in face) for face in ((0, 1, 2), (0, 1, 3), (0, 2, 3))]
    raw = b''.join(vertices)
    image = b'\x10\xfb' + len(raw).to_bytes(3, 'big') + b'\xef' + raw + b'\xfc'
    monkeypatch.setattr(models.runtime_rnc_chunk_models, 'observations', lambda *_: [group])
    assets = models.regions(image, [b'ram'])
    assert len(assets) == 1
    preview = models.preview(image, assets[0], {})
    assert len(preview['vertices']) == 4 and preview['triangles'] == 3
    damaged = bytearray(image)
    damaged[20] ^= 1
    assert not models.regions(bytes(damaged), [b'ram'])
    with pytest.raises(formats.AssetError):
        models.preview(bytes(damaged), assets[0], {})
    assets[0]['meshes'][0]['faces'][0][0] = 999
    with pytest.raises(formats.AssetError):
        models.preview(image, assets[0], {})


def test_generated_vertices_require_many_positions_and_revalidate_the_resource(monkeypatch):
    from .test_shpn_images import literal

    positions = [struct.pack('>3h', i*3, (i*i)%97, (i*7)%53) for i in range(24)]
    source = b''.join(p + bytes([i+1])*10 for i,p in enumerate(positions))
    vertices = [p + bytes([i+64])*10 for i,p in enumerate(positions)]
    faces = [tuple(vertices[(i+j)%24] for j in (0,1,2)) for i in range(24)]
    image = literal(source)
    monkeypatch.setattr(models.runtime_rnc_chunk_models, 'observations', lambda *_: [faces])
    asset, = models.regions(image, [b'ram'])
    assert asset['layout'] == models.POSITION_LAYOUT
    preview = models.preview(image, asset, {})
    assert len(preview['vertices']) == 24 and preview['triangles'] == 24
    assert not preview['materials'] and 'not reconstructed' in preview['note']
    damaged = bytearray(image);damaged[20] ^= 1
    with pytest.raises(formats.AssetError):
        models.preview(bytes(damaged), asset, {})
    monkeypatch.setattr(models.runtime_rnc_chunk_models, 'observations', lambda *_: [faces[:8]])
    assert not models.regions(image, [b'ram'])
    monkeypatch.setattr(models.runtime_rnc_chunk_models, 'observations', lambda *_: [[faces[0]]*24])
    assert not models.regions(image, [b'ram'])
