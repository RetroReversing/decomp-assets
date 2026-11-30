"""Repeated cartridge copies support captured geometry without claiming provenance."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_repeated_models


def fixture(*, planar=False, copies=2):
    points = [(0, 0, 0), (20, 0, 0), (0, 20, 0), (0, 0, 0 if planar else 20)]
    vertices = b''.join(struct.pack('>hhhHhhBBBB', *point, index+1, 30, 40, 255, 128, 64, 255)
                        for index, point in enumerate(points))
    image = b''.join(bytes(32)+vertices for _ in range(copies))+bytes(32)
    ram = bytearray(2048)
    ram[0x100:0x140] = vertices
    commands = [(0x01004008, 0x80000100), (0x05000204, 0), (0x05000406, 0),
                (0x05000602, 0), (0xdf000000, 0)]
    for i, command in enumerate(commands):
        struct.pack_into('>II', ram, 0x200+i*8, *command)
    return image, bytes(ram)


def test_repeated_vertices_preview_without_unique_source_claim():
    image, ram = fixture()
    assets = runtime_repeated_models.regions(image, [ram])
    assert len(assets) == 1 and assets[0]['copies'] == [32, 128]
    result = n64.preview(image, assets[0], {})
    assert result['media'] == 'model' and result['triangles'] == 3
    assert result['details']['copies'] == 2 and 'not identified' in result['note']
    for offset in assets[0]['copies']:
        changed = bytearray(image);changed[offset] ^= 1
        with pytest.raises(formats.AssetError):
            n64.preview(bytes(changed), assets[0], {})


def test_flat_single_or_excessive_copies_are_not_classified():
    for kwargs in ({'planar': True}, {'copies': 1}, {'copies': 65}):
        image, ram = fixture(**kwargs)
        assert not runtime_repeated_models.regions(image, [ram])


def test_cancellation_propagates():
    image, ram = fixture()
    def stop():
        raise InterruptedError()
    with pytest.raises(InterruptedError):
        runtime_repeated_models.regions(image, [ram], check=stop)


def test_later_captured_batches_are_not_dropped(monkeypatch):
    image, ram = fixture()
    vertices, commands = runtime_repeated_models.runtime_zip_models._batches([ram], lambda: None)[0]
    monkeypatch.setattr(runtime_repeated_models.runtime_zip_models, '_batches',
                        lambda snapshots, check: [(bytes(len(vertices)), commands)] * 512 + [(vertices, commands)])
    assert len(runtime_repeated_models.regions(image, [ram])) == 1
