"""Bounded LSB streams are only images when a submitted task confirms them."""
import struct

import pytest

from decompassets import formats, n64
from decompassets.n64 import runtime_lsb_lz as textures


def pack(raw):
    bits = []
    for byte in raw[17:]:
        bits.append(0)
        bits.extend((byte >> i) & 1 for i in range(8))
    packed = bytearray((len(bits)+7)//8)
    for i, value in enumerate(bits):
        packed[i//8] |= value << (i%8)
    return struct.pack('>IHH',len(raw),4,3)+raw[:17]+packed


def fixture():
    palette = bytes((i*19+1)%256 for i in range(32))
    pixels = bytes((i*37+i//11)%256 for i in range(128))
    raw = palette+pixels
    packed = pack(raw)
    image = bytearray(bytes(0x400)+b'\xff'.join([packed]*4)+bytes(0x400))
    ram = bytearray(0x2000)
    ram[0x7e0:0x800] = palette
    ram[0x800:0x880] = pixels
    commands = [(0xfd100000,0x7e0),(0xe8000000,0),(0xf5000100,0x07000000),
                (0xe6000000,0),(0xf0000000,0x0703c000),(0xe7000000,0),
                (0xfd500000,0x800),(0xf5500000,0x07000000),(0xe6000000,0),
                (0xf3000000,0x0703f000),(0xe7000000,0),(0xf5400000,0),
                (0xf2000000,0x0003c03c),(0xdf000000,0)]
    for index, command in enumerate(commands):
        struct.pack_into('>2I',ram,0x100+8*index,*command)
    task = bytearray(64)
    struct.pack_into('>I',task,0,1)
    struct.pack_into('>2I',task,48,0x100,len(commands)*8)
    return image,ram,task,raw


def test_captured_complete_texture_and_duplicate_streams():
    image,ram,task,raw = fixture()
    assert textures.has_resources(image)
    assert textures.has_resources(b'\x00\x04\x00\x03'+image)
    assets = textures.regions(image,[(ram,task)])
    assert len(assets) == 4
    assert textures.decode(image[assets[0]['offset']:assets[0]['offset']+assets[0]['size']])[0] == raw
    assert n64.preview(image,assets[0],{})['media'] == 'image'
    image[assets[0]['offset']+8] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(image,assets[0],{})


def test_rejects_unobserved_truncated_and_mismatched_data():
    image,ram,task,raw = fixture()
    assert not textures.regions(image,[])
    ram[0x800] ^= 1
    assert not textures.regions(image,[(ram,task)])
    assert textures.decode(pack(raw)[:-1]) is None
    assert textures.decode(struct.pack('>IHH',160,16,16)+bytes(160)) is None


def test_overlapping_copy_and_out_of_bounds_copy():
    # Seventeen seed bytes then one copy: flag 1, distance 1, length 4.
    header = struct.pack('>IHH',21,4,3)+b'A'*17
    assert textures.decode(header+b'\x07') == (b'A'*21,len(header)+1)
    # A copy cannot overrun the declared output.
    assert textures.decode(header+b'\xff') is None
