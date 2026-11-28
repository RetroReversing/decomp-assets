import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_indexed_archive_textures as textures


def test_task_reached_segmented_texture_and_palette(monkeypatch):
    ram = bytearray(0x3000)
    pixels = bytes(range(256))*4
    palette = bytes(range(256))*2
    ram[0x1000:0x1400] = pixels
    ram[0x1800:0x1a00] = palette
    commands = [
        (0xbc001406, 0x1000), (0xbc001806, 0x1800), (0xbc000006, 0),
        (0x06000000, 0x00000200), (0xb8000000, 0),
    ]
    struct.pack_into('>10I', ram, 0x100, *(x for pair in commands for x in pair))
    commands = [(0xfd100000, 0x06000000), (0xe8000000, 0),
                (0xf5000100, 0x07000000), (0xe6000000, 0),
                (0xf0000000, 0x073fc000), (0xe7000000, 0),
                (0xfd500000, 0x05000000), (0xf5500000, 0x07014050),
                (0xe6000000, 0), (0xf3000000, 0x071ff200),
                (0xe7000000, 0), (0xf5480800, 0x00014050),
                (0xf2000000, 0x0007c07c), (0xb8000000, 0)]
    struct.pack_into('>28I', ram, 0x200, *(x for pair in commands for x in pair))
    monkeypatch.setattr(textures.runtime_direct_models, '_tasks', lambda _: [0x100])
    result = textures.observations(ram)
    assert len(result) == 1
    assert next(iter(result.values())) == pixels
    ram[0x200+9*8+4:0x200+9*8+8] = bytes(4)
    assert not textures.observations(ram)


def test_preview_checks_texture_and_palette(monkeypatch):
    pixels = bytes(range(256))*4
    monkeypatch.setattr(textures.indexed_runtime_archive, 'unpack', lambda *_: pixels)
    import hashlib
    asset = dict(offset=0, size=1, compressed=True, digest=hashlib.sha256(pixels).hexdigest(),
                 textures=[dict(offset=0, width=32, height=32, palette=(bytes(range(256))*2).hex(),
                                preview_settings=dict(format='ci8'))],
                 preview_settings={}, reason='captured')
    assert textures.preview(b'x', asset, {})['details']['width'] == 32
    asset['digest'] = 'bad'
    with pytest.raises(formats.AssetError):
        textures.preview(b'x', asset, {})


def test_regions_group_unique_textures_and_reject_ambiguous_matches(monkeypatch):
    pixels = bytes(range(256))*4
    other = bytes(reversed(range(256)))*4
    palette = bytes(range(256))*2
    rows = [dict(start=1, end=2, compressed=True), dict(start=2, end=3, compressed=True)]
    monkeypatch.setattr(textures.indexed_runtime_archive, 'members', lambda *_: rows)
    monkeypatch.setattr(textures.indexed_runtime_archive, 'unpack',
                        lambda _, row: pixels+other if row['start'] == 1 else other)
    monkeypatch.setattr(textures, 'observations', lambda *_: {
        (32, 32, b'a', palette): pixels, (32, 32, b'b', palette): other})
    result = textures.regions(b'abc', [b'ram'])
    assert len(result) == 1
    assert result[0]['offset'] == 1
    assert result[0]['texture_count'] == 1
    assert result[0]['textures'][0]['offset'] == 0


def test_f3dex2_task_loads_ci4_before_its_palette(monkeypatch):
    ram = bytearray(0x3000)
    pixels = bytes(range(256))*8
    palette = bytes(range(32))
    ram[0x1000:0x1800] = pixels
    ram[0x1800:0x1820] = palette
    commands = [(0xdb060000, 0), (0xdb060014, 0x1000), (0xdb060010, 0x1800),
                (0xde000000, 0x00000200), (0xdf000000, 0)]
    struct.pack_into('>10I', ram, 0x100, *(x for pair in commands for x in pair))
    commands = [(0xfd500000, 0x05000000), (0xf5500000, 0x07098260),
                (0xe6000000, 0), (0xf3000000, 0x073ff200),
                (0xe7000000, 0), (0xf5400800, 0x00098260),
                (0xf2000000, 0x000fc0fc), (0xfd100000, 0x04000000),
                (0xe8000000, 0), (0xf5000100, 0x07000000), (0xe6000000, 0),
                (0xf0000000, 0x0703c000), (0xe7000000, 0), (0xdf000000, 0)]
    struct.pack_into('>28I', ram, 0x200, *(x for pair in commands for x in pair))
    monkeypatch.setattr(textures.runtime_direct_models, '_tasks', lambda _: [0x100])
    result = textures.observations(ram)
    assert len(result) == 1
    assert next(iter(result.values())) == pixels
    assert next(iter(result))[3] == palette
    struct.pack_into('>I', ram, 0x200+11*8+4, 0x073fc000)
    assert not textures.observations(ram)


def test_offset_only_archive_requires_every_compressed_extent():
    from decompassets.n64 import indexed_runtime_archive as archive
    image = bytearray(512)
    image[4:20] = archive.MAGIC
    start = 128
    for i in range(17):
        struct.pack_into('>I', image, 20+i*4, 0x80000000 | start+i*8)
    for i in range(16):
        struct.pack_into('>I', image, start+i*8, 8)
    assert len(archive.compressed_members(image)) == 16
    struct.pack_into('>I', image, start+3*8, 9)
    assert not archive.compressed_members(image)


def test_offset_only_archive_may_include_stored_members():
    from decompassets.n64 import indexed_runtime_archive as archive
    image = bytearray(512)
    image[4:20] = archive.MAGIC
    start = 128
    for i in range(18):
        struct.pack_into('>I', image, 20+i*4, (0 if i == 8 else 0x80000000) | start+i*8)
    for i in range(17):
        if i != 8:
            struct.pack_into('>I', image, start+i*8, 8)
    rows = archive.compressed_members(image)
    assert len(rows) == 17
    assert not rows[8]['compressed']
    assert archive.unpack(image, rows[8]) == bytes(8)
    struct.pack_into('>I', image, 20+7*4, start+7*8)
    assert not archive.compressed_members(image)
