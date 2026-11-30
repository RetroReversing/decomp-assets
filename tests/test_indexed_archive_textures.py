import struct

import pytest

from decompassets import formats
from decompassets.n64 import indexed_archive_textures as textures


def member():
    data = bytearray(0x840)
    data[8:0x808] = bytes(range(256))*8
    data[0x810:0x830] = bytes(range(32))
    for i, (x, y, z) in enumerate(((0, 0, 0), (10, 0, 0), (0, 10, 0))):
        data.extend(struct.pack('>3hH2h4B', x, y, z, 0, 0, 0, 255, 255, 255, 255))
    commands = [
        (0x01003006, 0x03000840), (0x05000204, 0),
        (0xfd500000, 0x03000008), (0xf5500000, 0x07098260), (0xe6000000, 0),
        (0xf3000000, 0x073ff200), (0xe7000000, 0), (0xf5400800, 0x00098260),
        (0xf2000000, 0x000fc0fc), (0xfd100000, 0x03000810), (0xe8000000, 0),
        (0xf5000100, 0x07000000), (0xe6000000, 0), (0xf0000000, 0x0703c000),
        (0xe7000000, 0), (0x01003006, 0x03000840), (0x05000204, 0), (0xdf000000, 0),
    ]
    for command in commands:
        data.extend(struct.pack('>II', *command))
    return data


def test_closed_archive_mesh_proves_bounded_indexed_texture(monkeypatch):
    data = member()
    monkeypatch.setattr(textures.indexed_runtime_archive, 'members', lambda *_: [])
    monkeypatch.setattr(textures.indexed_runtime_archive, 'compressed_members',
                        lambda *_: [dict(index=1, start=0, end=4, compressed=True)])
    monkeypatch.setattr(textures.indexed_runtime_archive, 'unpack', lambda *_: bytes(data))
    rows = textures.regions(b'test')
    assert len(rows) == 1 and rows[0]['texture_count'] == 1
    assert rows[0]['confidence'] == 'inferred'
    choice = rows[0]['textures'][0]
    assert choice['preview_settings']['width'] == 64
    assert choice['frames'] == choice['palettes'] == 1
    assert choice['levels'][0]['height'] == 64
    image = textures.preview(b'test', rows[0], {})
    assert image['media'] == 'image' and image['details']['width'] == 64
    data[8] ^= 1
    with pytest.raises(formats.AssetError, match='changed'):
        textures.preview(b'test', rows[0], {})


def test_archive_texture_refuses_wrong_segment_truncated_palette_and_open_mesh():
    data = member()
    assert len(textures.textures(bytes(data))) == 1
    commands = 0x870
    wrong_segment = data.copy()
    struct.pack_into('>I', wrong_segment, commands + 2*8 + 4, 0x05000008)
    assert not textures.textures(bytes(wrong_segment))
    invalid_palette = data.copy()
    struct.pack_into('>I', invalid_palette, commands + 9*8 + 4, 0x030ffff8)
    assert not textures.textures(bytes(invalid_palette))
    command_pixels = data.copy()
    command_pixels.extend(bytes(2048))
    struct.pack_into('>I', command_pixels, commands + 2*8 + 4, 0x03000870)
    assert not textures.textures(bytes(command_pixels))
    unclosed = data.copy()
    unclosed[-8:] = bytes(8)
    assert not textures.textures(bytes(unclosed))


def test_does_not_borrow_texture_from_next_list():
    data = member()
    commands = 0x870
    first = data[commands:commands+16] + struct.pack('>II', 0xdf000000, 0)
    second = data[commands+16:]
    data[commands:] = first + second
    assert not textures.textures(bytes(data))
