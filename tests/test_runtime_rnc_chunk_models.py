import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rnc_chunk_models as models


def test_geometry_requires_full_vertex_records_and_checks_resource(monkeypatch):
    vertices = [struct.pack('>3h', *point) + bytes([i+17])*10 for i, point in enumerate(((0, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)))]
    group = [tuple(vertices[i] for i in face) for face in ((0, 1, 2), (0, 1, 3), (0, 2, 3))]
    raw = bytearray(b''.join(vertices))
    layout = {'size': len(raw), 'chunks': [(8, 40)]}
    monkeypatch.setattr(models, 'observations', lambda *_: [group])
    monkeypatch.setattr(models.rnc, 'chunked', lambda *_: layout)
    monkeypatch.setattr(models.rnc, 'unpack_chunked', lambda *_, **__: bytes(raw))
    image = b'RNC\x81' + bytes(44)
    found = models.regions(image, [b'ram'])
    assert len(found) == 1
    result = models.preview(image, found[0], {})
    assert len(result['vertices']) == 4 and result['triangles'] == 3
    raw[-1] ^= 1
    assert not models.regions(image, [b'ram'])
    with pytest.raises(formats.AssetError):
        models.preview(image, found[0], {})


def test_large_resource_search_matches_unaligned_complete_records():
    vertices = {bytes([i]) * 16 for i in range(1, 65)}
    raw = b'\xff' * 17 + b'\x09' * 16 + b'\xff' * 32000 + b'\x2a' * 16
    assert models._present_vertices(raw, vertices, lambda: None) == {b'\x09' * 16, b'\x2a' * 16}
