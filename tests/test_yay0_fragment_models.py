"""Archive, relocation and local geometry validation for compressed fragments."""
import struct

import pytest

from decompassets import formats
from decompassets.n64 import preview
from decompassets.n64 import yay0_fragment_models as models


def fragment():
    data = bytearray(0x200)
    data[8:16] = b'FRAGMENT'
    struct.pack_into('>II', data, 0x20, 0x3c088ff0, 0x25080080)
    struct.pack_into('>I', data, 0x90, 0x8ff00100)
    struct.pack_into('>II', data, 0x100, 0x01003006, 0x8ff00180)
    struct.pack_into('>II', data, 0x108, 0x05000204, 0)
    struct.pack_into('>II', data, 0x110, 0xdf000000, 0)
    for i, xyz in enumerate(((0, 0, 0), (12, 0, 0), (0, 12, 0))):
        struct.pack_into('>3hH2h4B', data, 0x180+i*16, *xyz, 0, 0, 0, 255, 255, 255, 255)
    return bytes(data)


def literal_yay(data):
    masks = bytes([255])*(((len(data)+31)//32)*4)
    start = 16+len(masks)
    return b'Yay0' + struct.pack('>3I', len(data), start, start) + masks + data


def archive():
    raw = fragment()
    packed = b'PERS-SZP' + struct.pack('>4I', 24, len(raw), len(raw), 0) + literal_yay(raw)
    packed += bytes((-len(packed))%16)
    header = 16+3*16
    size = header+3*len(packed)
    rows = b''.join(struct.pack('>4I', header+i*len(packed), len(packed), 0, 0) for i in range(3))
    return b'\x11'*16 + struct.pack('>4I', 0xef, 0, size, 3) + rows + packed*3


def test_finds_and_previews_valid_local_meshes():
    image = archive()
    assets = models.regions(image)
    assert len(assets) == 3
    result = preview(image, assets[0], {'mesh': 0})
    assert result['vertices'] == [(0, 0, 0), (12, 0, 0), (0, 12, 0)]
    assert result['surfaces'][0]['indices'] == (0, 1, 2)
    with pytest.raises(formats.AssetError):
        preview(image, assets[0], {'mesh': 1})


def test_rejects_bad_archive_and_uncorroborated_or_changed_mesh():
    image = bytearray(archive())
    assets = models.regions(image)
    changed = bytearray(image)
    changed[assets[0]['offset']] = 0
    with pytest.raises(formats.AssetError):
        models.preview(bytes(changed), assets[0], {})
    image[16+16+8] = 1
    assert not models.regions(bytes(image))
    raw = bytearray(fragment())
    raw[0x90:0x94] = bytes(4)
    assert not models._meshes(raw)
