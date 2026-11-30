import struct

import pytest

from decompassets import formats
from decompassets.n64 import iguana_textures, preview

from .test_rnc import literal_block


def fixture(bad_index=False):
    header = b'!IgUaNa!' + bytes(44)
    vertices = b''.join(struct.pack('<3h8x', *point) for point in [(0, 0, 0), (16, 0, 0), (0, 16, 0)])
    commands = bytes([4, 0, 0, 3, 0, 6, 0, 1, 3 if bad_index else 2, 0, 1])
    directory = struct.pack('<32s6I', b'qvert', 0xcdcdcdcd, 14, 3, 0, 0, len(header))
    directory += struct.pack('<32s6I', b'qcmd', 0xcdcdcdcd, 1, len(commands), 0, 0, len(header)+len(vertices))
    decoded = header+vertices+commands+directory
    packed = literal_block(decoded)[18:]
    payload = packed+bytes(len(packed)%2)
    return struct.pack('>4sIIH4xH', b'RNC\x81', len(decoded), len(payload), 1, len(packed))+payload


def test_iguana_model_uses_loaded_vertex_indices():
    image = fixture()
    models=[]
    assert not iguana_textures.regions(image,models=models)
    asset, = models
    assert asset['offset']==20 and asset['container_offset']==0
    result = preview(image,asset,{'mesh':0})
    assert result['vertices']==[(0, 0, 0), (16, 0, 0), (0, 16, 0)]
    assert result['triangles']==1 and result['edges']==[(0,1),(0,2),(1,2)]
    with pytest.raises(formats.AssetError):
        preview(image,asset,{'mesh':1})
    models.clear()
    iguana_textures.regions(fixture(bad_index=True),models=models)
    assert not models


def test_iguana_model_locates_vertices_in_a_variable_sized_page():
    data, _ = iguana_textures.unpack(fixture(), 0)
    # Move the vertex and command payload to the second 4 KiB page and update
    # both bounded directory offsets, keeping the vertex-cache commands intact.
    vertices_at = 4096+16
    old_vertices = 52
    old_commands = old_vertices+3*14
    old_directory = old_commands+11
    moved = bytearray(data[:old_vertices] + bytes(vertices_at-old_vertices) + data[old_vertices:])
    directory = old_directory+vertices_at-old_vertices
    struct.pack_into('<I', moved, directory+52, vertices_at)
    struct.pack_into('<I', moved, directory+56+52, vertices_at+3*14)
    pages = [bytes(moved[i:i+4096]) for i in range(0, len(moved), 4096)]
    packed = [literal_block(page)[18:] for page in pages]
    payload = b''.join(page+bytes(len(page)%2) for page in packed)
    image = struct.pack(f'>4sIIH4x{len(packed)}H', b'RNC\x81', len(moved), len(payload), len(packed),
                        *(len(page) for page in packed))+payload
    models = []
    assert not iguana_textures.regions(image, models=models)
    asset, = models
    assert asset['offset'] == 18+2*len(packed)+len(packed[0])+(len(packed[0])%2)
    assert preview(image, asset, {'mesh':0})['triangles'] == 1
