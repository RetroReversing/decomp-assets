"""Runtime sprite evidence must link the bank, loader, tiles and palette candidates."""
import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_rle_sprites as sprites


def fixture():
    colors = bytes((i*37+11) % 256 for i in range(1536))
    common = b''.join(bytes([0xa0+len(colors[i:i+32])-1])+colors[i:i+32]
                      for i in range(0, len(colors), 32))+b'\xff'
    image = bytearray(0x20000)
    image[0x80:0x80+len(common)] = common
    base = 0x1000
    offsets = [0]
    frames = []
    for index in range(8):
        data = bytes((i*13+index*7) % 256 for i in range(4096))
        encoded = b''.join(bytes([len(data[i:i+127])])+data[i:i+127] for i in range(0, 4096, 127))
        encoded += bytes(-len(encoded) % 4)
        image[base+offsets[-1]:base+offsets[-1]+len(encoded)] = encoded
        offsets.append(offsets[-1]+len(encoded))
        frames.append(data)
    table = base+offsets[-1]
    assert table % 4 == 0
    for i, offset in enumerate(offsets):
        struct.pack_into('>I', image, table+4*i, 0x05000000+offset)
    ram = bytearray(0x6000)
    ram[0x1000:0x2000] = frames[0]
    ram[0x4000:0x4600] = colors
    for at, pointer in ((0x2000, 0x80001000), (0x2040, 0x80001800)):
        commands = [(0xfd500000, pointer), (0xf5500000, 0x07000000), (0xe6000000, 0),
                    (0xf3000000, 0x073ff100), (0xe7000000, 0), (0xf5481000, 0), (0xf2000000, 0x000fc07c)]
        for i, pair in enumerate(commands):
            struct.pack_into('>II', ram, at+8*i, *pair)
    const = lambda value: dict(kind='constant', value=value)
    def read(vram, code, **kwargs):
        if vram == 0x80001000:
            return dict(events=[dict(kind='call', block=0, args=[const(0x80), const(0x80003000), const(len(common))]),
                                dict(kind='call', block=0, args=[const(0x80003000), const(0x80004000)])])
        return dict(events=[dict(kind='store', value=const(0x80004000+i*512)) for i in range(3)])
    context = dict(read_code=read, functions=[dict(vram=0x80001000, rom_offset=0x20, size=4),
                                               dict(vram=0x80002000, rom_offset=0x24, size=4)])
    return image, ram, context


def test_inferred_palette_bank_has_verified_frames_and_preview():
    image, ram, context = fixture()
    asset, = sprites.regions(image, [ram], context)
    assert (asset['frames'], asset['palettes'], asset['width'], asset['height']) == (8, 3, 64, 64)
    assert asset['observed_frames'] == [0]
    assert sprites.preview(image, asset, {'frame': 0, 'palette': 0})['media'] == 'image'
    image[asset['offset']] ^= 1
    with pytest.raises(formats.AssetError):
        sprites.preview(image, asset, {})


def test_requires_frame_tiles_palettes_and_unambiguous_loader():
    image, ram, context = fixture()
    ram[0x1000] ^= 1
    assert not sprites.regions(image, [ram], context)
    image, ram, context = fixture()
    ram[0x2040] = 0
    assert not sprites.regions(image, [ram], context)
    image, ram, context = fixture()
    ram[0x4000] ^= 1
    assert not sprites.regions(image, [ram], context)
    image, ram, context = fixture()
    context['functions'].pop()
    assert not sprites.regions(image, [ram], context)


def test_window_decoder_rejects_bad_references_and_truncation():
    assert sprites.decode_window(b'\x00\xff') is None
    assert sprites.decode_window(b'\x80\x00') is None
    assert sprites.decode_sprite(b'\x04abc', 4) is None
