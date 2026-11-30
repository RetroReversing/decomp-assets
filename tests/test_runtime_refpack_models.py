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
