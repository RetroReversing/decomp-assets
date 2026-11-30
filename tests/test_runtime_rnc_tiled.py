"""Captured tiled images need complete task, palette, coverage and unique RNC bytes."""
import base64
import struct
import zlib

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_rnc_tiled as tiled

from .test_rnc import literal_block


def fixture():
    ram = bytearray(0x4000)
    for offset, value in ((0, 1), (8, 0x80000700), (16, 0x80000720), (24, 0x80000800),
                          (28, 0x100), (48, 0x80001000)):
        struct.pack_into('>I', ram, 0x400+offset, value)
    name = b'RSP Gfx ucode F3DLX 1.23 synthetic\0'
    ram[0x800:0x800+len(name)] = name
    pixels = bytes((i % 251 for i in range(16*8)))
    palette = bytes.fromhex('f80107c1003fffff') * 64
    ram[0x2000:0x2080] = pixels
    ram[0x2080:0x2280] = palette
    commands = [(0xbc000406, 0x2000), (0xba000e02, 0x8000)]
    for left, right in ((0, 7), (8, 15)):
        coord0, coord1 = left*4 << 12, (right*4 << 12) | 7*4
        commands.extend([(0xfd08000f, 0x01000000), (0xf5080200, 0x07000000),
                         (0xe6000000, 0), (0xf4000000 | coord0, 0x07000000 | coord1),
                         (0xe7000000, 0), (0xf5080200, 0), (0xf2000000 | coord0, coord1)])
        if left == 0:
            commands.extend([(0xfd100000, 0x01000080), (0xe8000000, 0), (0xf5000100, 0x07000000),
                             (0xe6000000, 0), (0xf0000000, 0x073fc000), (0xe7000000, 0)])
        commands.append((0xb1000204, 0x04060000))
    commands.append((0xb8000000, 0))
    for i, cmd in enumerate(commands):
        struct.pack_into('>II', ram, 0x1000+i*8, *cmd)
    decoded = b'synthetic resource' + pixels + palette
    block = literal_block(decoded)
    return bytes(16)+block, bytes(ram), pixels, palette, commands


def test_complete_tiled_image_matches_unique_checksum_valid_resource():
    image, ram, pixels, palette, _ = fixture()
    observed = tiled.observations([ram])
    assert observed == [(pixels, palette, 16, 8)]
    assets = tiled.regions(image, [ram])
    assert len(assets) == 1 and assets[0]['texture_count'] == 1
    texture = assets[0]['textures'][0]
    assert (texture['frames'], texture['palettes'], texture['palette_entries']) == (1, 1, [256])
    assert texture['preview_settings']['format'] == 'ci8'
    result = n64.preview(image, assets[0], {})
    assert result['media'] == 'image' and result['details']['width'] == 16
    png = base64.b64decode(result['data_url'].split(',', 1)[1])
    assert png.startswith(b'\x89PNG\r\n\x1a\n') and zlib.crc32(png)
    damaged = bytearray(image)
    damaged[-1] ^= 1
    with pytest.raises(formats.AssetError):
        tiled.preview(bytes(damaged), assets[0], {})


@pytest.mark.parametrize('case', ['incomplete_tiles', 'no_lookup', 'no_palette', 'no_draw', 'bad_task'])
def test_rejects_incomplete_or_unproven_runtime_images(case):
    image, ram, _, _, commands = fixture()
    ram = bytearray(ram)
    if case == 'incomplete_tiles':
        # Remove the second tile's load command without changing the end marker.
        offsets = [i for i, (word, _) in enumerate(commands) if word >> 24 == 0xfd and word != 0xfd100000]
        struct.pack_into('>I', ram, 0x1000+offsets[1]*8, 0)
    elif case == 'no_lookup':
        struct.pack_into('>I', ram, 0x100c, 0)
    elif case == 'no_palette':
        index = next(i for i, (word, _) in enumerate(commands) if word == 0xfd100000)
        struct.pack_into('>I', ram, 0x1000+index*8, 0)
    elif case == 'no_draw':
        for i, (word, _) in enumerate(commands):
            if word >> 24 == 0xb1:
                struct.pack_into('>I', ram, 0x1000+i*8, 0)
    else:
        struct.pack_into('>II', ram, 0x1000, 0x06000000, 0x03000000)
    assert not tiled.observations([bytes(ram)])
    assert not tiled.regions(image, [bytes(ram)])


def test_ambiguous_sources_are_previewable_and_explicit():
    image, ram, pixels, palette, _ = fixture()
    duplicated = image + image[16:]
    assets = tiled.regions(duplicated, [ram])
    assert len(assets) == 2
    for asset in assets:
        assert len(asset['textures'][0]['source_candidates']) == 2
        assert 'unknown' in n64.preview(duplicated, asset, {})['details']['note']
    repeated = bytes(16) + literal_block((pixels + palette) * 2)
    assets = tiled.regions(repeated, [ram])
    assert len(assets) == 1 and len(assets[0]['textures'][0]['source_candidates']) == 2
    assert 'unknown' in n64.preview(repeated, assets[0], {})['details']['note']


def test_rejects_too_many_sources_and_corrupt_compressed_matches():
    image, ram, _, _, _ = fixture()
    assert not tiled.regions(image + image[16:] * 16, [ram])
    corrupted = bytearray(image)
    corrupted[-1] ^= 1
    assert not tiled.regions(bytes(corrupted), [ram])
