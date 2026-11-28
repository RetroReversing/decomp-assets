"""Compressed sprite previews require a complete table and a captured palette."""
import struct

from decompassets import n64
from decompassets.n64 import runtime_sprite_streams as sprites


def fixture():
    pixels = bytes(range(256))
    packed = b''.join(b'\0'+pixels[i:i+8] for i in range(0,len(pixels),8)) + b'\1\0\0'
    header = struct.pack('>IHHHH',0,1,1,25,2)
    groups = struct.pack('>II',0,len(packed))+bytes(12)
    entry = struct.pack('>IIhhHHIHBB',0,len(packed),0,0,32,8,0,256,0,9)
    image = header+groups+entry+bytes(24)+b'\xff'*6+bytes(10)+packed
    palette = bytes(range(256))*2
    ram = bytearray(2048)
    commands = [(0xfd100000,0x80000400),(0xe8000000,0),(0xf5000100,0x07000000),
                (0xe6000000,0),(0xf0000000,0x073fc000),(0xe7000000,0),
                (0xfd48001f,0x80000200),(0xf5480800,0x07000000),(0xe6000000,0),
                (0xf4000000,0x0707c01c),(0xe7000000,0),(0xf5480800,0),
                (0xf2000000,0x0007c01c)]
    ram[0:len(commands)*8] = b''.join(struct.pack('>II',*cmd) for cmd in commands)
    ram[512:768] = pixels
    ram[1024:1536] = palette
    return image, bytes(ram), pixels, palette


def test_captured_indexed_sprite_preview():
    image, ram, pixels, palette = fixture()
    assets = sprites.regions(image,[ram])
    assert len(assets) == 1
    asset = assets[0]
    assert (asset['width'],asset['height']) == (32,8)
    assert bytes.fromhex(asset['palette']) == palette
    assert sprites.unpack(image[asset['offset']:asset['offset']+asset['size']],256) == pixels
    assert sprites.preview(image,asset,{})['data_url'].startswith('data:image/png;base64,')
    assert n64.preview(image,asset,{})['data_url'].startswith('data:image/png;base64,')


def test_rejects_changed_pixels_tables_and_invalid_backreferences():
    image, ram, _, _ = fixture()
    altered = bytearray(ram)
    altered[530] ^= 1
    assert not sprites.regions(image,[altered])
    damaged = bytearray(image)
    damaged[24+4] ^= 1
    assert not list(sprites.banks(damaged))
    assert sprites.unpack(b'\x01\x60',2) is None
    assert sprites.unpack(b'\x01\0\0',2) is None


def test_backreferences_and_exact_stream_extent():
    stream = b'\x0c' + b'ab' + b'\xfe\0\0'
    assert sprites.unpack(stream,4) == b'abab'
    assert sprites.unpack(stream+b'\0',4) is None
    assert sprites.unpack(stream,3) is None
    assert sprites.unpack(stream[:-1],4) is None
