"""Task-backed dictionary sprites require complete, unambiguous evidence."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_deflate_ci8
from decompassets.n64 import runtime_dictionary_sprites as sprites


def fixture():
    dictionary = bytes(range(256))
    # 64 dictionary pairs make 128 pixels; the flag stream keeps pair order.
    source = bytes.fromhex('16000080') + bytes([8]) + bytes(8) + bytes([0x80, 0x81])*32
    image = bytearray(0x2000)
    for at in (0x40, 0x48, 0x50, 0x58):
        struct.pack_into('>II', image, at, 0x100, 0x200)
    image[0x100:0x200] = dictionary
    image[0x400:0x400+len(source)] = source
    pixels = bytes([0, 1, 2, 3])*32
    palette = bytes(range(256))*2
    ram = bytearray(0x2000)
    ram[0x100:0x200] = dictionary
    ram[0x400:0x400+len(source)] = source
    ram[0x1000:0x1080] = pixels
    return bytes(image), bytes(ram), pixels, palette, source, dictionary


def test_decoder_bounds_and_observed_stream():
    image, ram, pixels, palette, source, dictionary = fixture()
    assert sprites.decode(source, dictionary) == (pixels, len(source))
    assert sprites.decode(source[:-1], dictionary) is None
    assert sprites.decode(source, dictionary[:-1]) is None
    assert sprites.decode(bytes.fromhex('16000081')+source[4:], dictionary) is None
    assert sprites.decode(bytes.fromhex('16000000')+source[4:], dictionary) is None


def test_complete_task_resolves_and_previews_sprite(monkeypatch):
    image, ram, pixels, palette, source, dictionary = fixture()
    monkeypatch.setattr(runtime_deflate_ci8, '_observed', lambda ram, task: [(0x1000, 16, 8, palette)])
    assert sprites.has_resources(image)
    asset, = sprites.regions(image, [(ram, b'task')])
    assert (asset['offset'], asset['dictionary_offset'], asset['size']) == (0x400, 0x100, len(source))
    assert sprites.preview(image, asset, {})['media'] == 'image'
    assert n64.preview(image, asset, {})['media'] == 'image'
    changed = bytearray(image)
    changed[0x100] ^= 1
    with pytest.raises(formats.AssetError):
        sprites.preview(changed, asset, {})
    assert sprites.regions(image, [(ram[:0x1000] + bytes(0x80) + ram[0x1080:], b'task')]) == []


def test_missing_loaded_source_or_dictionary_and_ambiguous_pixels_are_rejected(monkeypatch):
    image, ram, pixels, palette, source, dictionary = fixture()
    monkeypatch.setattr(runtime_deflate_ci8, '_observed', lambda ram, task: [(0x1000, 16, 8, palette)])
    assert not sprites.regions(image, [(ram[:0x400] + bytes(len(source)) + ram[0x400+len(source):], b'task')])
    assert not sprites.regions(image, [(ram[:0x100] + bytes(256) + ram[0x200:], b'task')])
    ambiguous = bytearray(image)
    ambiguous[0x800:0x800+len(source)] = source
    ambiguous_ram = bytearray(ram)
    ambiguous_ram[0x800:0x800+len(source)] = source
    assert not sprites.regions(bytes(ambiguous), [(bytes(ambiguous_ram), b'task')])


@pytest.mark.parametrize(('source', 'expected'), [
    (bytes.fromhex('1600000700002141'), bytes([0, 1, 1, 0, 0, 0, 0])),
    (bytes.fromhex('17000004090041'), bytes([9, 9, 9, 9])),
    (bytes.fromhex('1800000503040506004a'), bytes([4, 4, 4, 4, 4])),
    (bytes.fromhex('16000005006305'), bytes([3, 3, 3, 3, 3])),
    (bytes.fromhex('16000002018080'), bytes([1, 0])),
])
def test_decoder_literal_runs_default_table_and_pair_order(source, expected):
    result = sprites.decode(source, bytes(range(256)))
    assert result == (expected, len(source))


def test_different_loaded_resources_with_same_pixels_are_ambiguous(monkeypatch):
    image, ram, pixels, palette, source, dictionary = fixture()
    monkeypatch.setattr(runtime_deflate_ci8, '_observed', lambda ram, task: [(0x1000, 16, 8, palette)])
    # The same pixels can also be represented as individual literal commands.
    second = bytes.fromhex('1600008000') + pixels
    image = bytearray(image)
    ram = bytearray(ram)
    image[0x800:0x800+len(second)] = second
    ram[0x800:0x800+len(second)] = second
    assert sprites.decode(second, dictionary)[0] == pixels
    assert not sprites.regions(bytes(image), [(bytes(ram), b'task')])
