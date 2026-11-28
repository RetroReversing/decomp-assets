"""Packed tiles require both a bounded resource and captured load evidence."""
import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_packed_tiles as packed


def fixture():
    palette = bytes(range(32))
    pixels = bytes((i*17+3) % 256 for i in range(128))
    decoded = bytearray(36)+palette+pixels
    struct.pack_into('>I', decoded, 12, 36)
    struct.pack_into('>I', decoded, 32, len(decoded))
    stream = bytes([0, len(decoded)-31])+decoded+b'\x05'
    stream += bytes((-len(stream)) % 4)
    resource = struct.pack('>I', len(stream)+4)+stream
    image = bytes(32)+resource+bytes(32)
    ram = bytearray(4096)
    ram[0x100:0x120] = palette
    ram[0x200:0x280] = pixels
    commands = [(0xfd100000,0x80000100),(0xe8000000,0),(0xf5000100,0x07000000),
                (0xe6000000,0),(0xf0000000,0x0703c000),(0xe7000000,0),(0xba000e02,0xc000),
                (0xfd48000f,0x80000200),(0xf5480400,0x07000000),(0xe6000000,0),
                (0xf4000000,0x0703c01c),(0xe7000000,0),(0xf5400400,0),(0xf2000000,0x0007c01c)]
    for index, words in enumerate(commands):
        struct.pack_into('>II',ram,0x400+index*8,*words)
    return image, bytes(ram), bytes(decoded)


def test_captured_tile_decodes_and_previews_with_its_palette():
    image, ram, decoded = fixture()
    assert packed.unpack(image[32:-32]) == decoded
    asset, = packed.regions(image,[ram])
    assert (asset['width'],asset['height'],asset['palette_format']) == (32,8,'ia16')
    result = n64.preview(image,asset,{})
    assert result['media'] == 'image'
    assert result['details']['format'] == 'ci4'
    assert result['data_url'].startswith('data:image/png;base64,')


def test_missing_or_changed_capture_and_bad_stream_stay_unrecognized():
    image, ram, _ = fixture()
    assert not packed.regions(image,[])
    altered = bytearray(ram)
    altered[0x200] ^= 1
    assert not packed.regions(image,[altered])
    asset, = packed.regions(image,[ram])
    broken = image[:asset['offset']+10]
    assert packed.unpack(broken[asset['offset']:]) is None
    with pytest.raises(AssetError):
        packed.preview(broken,asset,{})


def test_equivalent_copies_do_not_claim_a_unique_source():
    image, ram, _ = fixture()
    assets = packed.regions(image+image,[ram])
    assert len(assets) == 2
    assert all('loaded copy is unknown' in asset['reason'] for asset in assets)


def test_invalid_distance_and_missing_end_are_bounded():
    assert packed.unpack(struct.pack('>I',8)+b'\x0a\x01\x05\0') is None
    assert packed.unpack(struct.pack('>I',8)+b'\x08\x11\0\0') is None
    image, _, _ = fixture()
    budget = [8]
    assert packed.unpack(image[32:-32],budget=budget) is None
    assert budget == [0]


def test_scan_can_be_cancelled():
    image, ram, _ = fixture()
    def stop():
        raise RuntimeError('Stopped')
    with pytest.raises(RuntimeError,match='Stopped'):
        packed.regions(image,[ram],check=stop)


def test_intervening_palette_change_and_other_palette_index_are_not_claimed():
    image, ram, _ = fixture()
    changed = bytearray(ram)
    tile = 0x400+7*8
    changed[tile+8:tile+8+56] = changed[tile:tile+56]
    struct.pack_into('>II',changed,tile,0xba000e02,0x8000)
    assert not packed.regions(image,[changed])
    changed = bytearray(ram)
    struct.pack_into('>I',changed,tile+5*8+4,0x00100000)
    assert not packed.regions(image,[changed])


def test_all_byte_stream_operations_and_overlapping_copies():
    header = bytearray(36)
    struct.pack_into('>I',header,12,36)
    struct.pack_into('>I',header,32,56)
    stream = bytes([0,5])+header+bytes([24])+b'ABC'+bytes([33])+b'Z'+bytes([26,1,27,2,0,20,13,22,7,5])
    resource = struct.pack('>I',len(stream)+4)+stream
    result = packed.unpack(resource)
    assert result[:36] == header
    assert result[36:49] == b'ABC'+b'Z'*10
    value = int.from_bytes(b'ZZ','little')
    expected = [(value+2)&0xffff,(value+1)&0xffff,(value+35)&0xffff]
    assert result[49:55] == b''.join(value.to_bytes(2,'little') for value in expected)
    assert result[55] == result[54]
