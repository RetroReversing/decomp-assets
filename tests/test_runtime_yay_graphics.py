"""A segmented texture needs both its complete packed resource and captured segment."""

import struct

from decompassets import n64
from decompassets.n64 import runtime_yay_graphics


def fixture():
    pixels = bytes((i * 29) % 256 for i in range(256))
    vertices = bytearray(48)
    for i,(x,y) in enumerate(((0,0),(100,0),(0,100))):
        struct.pack_into('>3h',vertices,16*i,x,y,0)
    commands = [(0xfd900000, 0x01000000), (0xf5900000, 0x07000000), (0xe6000000, 0),
                (0xf3000000, 0x0707f000), (0xe7000000, 0), (0xf5800800, 0),
                (0xf2000000, (63 << 14) | (7 << 2)), (0x04000c2f, 0x01000100),
                (0xbf000000, 0x00000204), (0xb8000000, 0)]
    decoded = pixels + vertices + b''.join(struct.pack('>II',a,b) for a,b in commands) + bytes(80)
    mask = b'\xff' * (4*((len(decoded)+31)//32))
    offset = 16+len(mask)
    packed = b'Yay0'+struct.pack('>III',len(decoded),offset,offset)+mask+decoded
    image = bytes(0x100)+packed
    ram = bytearray(0x1000)
    ram[0x800:0x800+len(decoded)] = decoded
    struct.pack_into('>II',ram,0x80,0xdb060004,0x80000800)
    return image,ram,packed


def test_segmented_yay_texture_requires_complete_payload_and_assignment():
    image,ram,packed = fixture()
    assets = runtime_yay_graphics.regions(image,[ram])
    texture = next(asset for asset in assets if asset['kind']=='image')
    model = next(asset for asset in assets if asset['kind']=='3d model')
    assert texture['size'] == len(packed) and texture['textures'][0]['preview_settings']['offset'] == 0
    assert n64.preview(image,texture,{})['mime'] == 'image/png'
    assert n64.preview(image,model,{})['triangles'] == 1
    ram[0x888] ^= 1
    assert not runtime_yay_graphics.regions(image,[ram])
    ram[0x888] ^= 1
    ram[0x900] ^= 1
    assert not runtime_yay_graphics.regions(image,[ram])
    ram[0x900] ^= 1
    ram[0x87] ^= 8
    assert not runtime_yay_graphics.regions(image,[ram])
    assert runtime_yay_graphics.unpack(packed[:-1]) is None
