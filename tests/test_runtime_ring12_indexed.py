import struct

import pytest

from decompassets import formats
from decompassets.n64 import runtime_ring12_indexed


def fixture():
    pixels = bytes((i * 37 + i // 32) & 255 for i in range(32*36))
    palette = bytes((i * 13 + i // 2) & 255 for i in range(512))
    compressed = b''.join(b'\xff'+pixels[i:i+8] for i in range(0, len(pixels), 8))
    compressed += bytes(-len(compressed) % 8)
    header = struct.pack('>HHI', (len(pixels)+8)//8, len(compressed)//8, 0)
    image = bytes(64)+header+compressed+palette
    ram = bytearray(8192)
    ram[0x1000:0x1000+len(pixels)] = pixels
    ram[0x1600:0x1800] = palette
    commands = [(0xfd100000, 0x80001600), (0xe8000000, 0), (0xf5000100, 0x07000000),
                (0xe6000000, 0), (0xf0000000, 0x073fc000), (0xe7000000, 0),
                (0xfd500000, 0x80001000), (0xf5500000, 0x07080200), (0xe6000000, 0),
                (0xf3000000, 0x0723f200), (0xe7000000, 0), (0xf5480800, 0x00080200),
                (0xf2000000, 0x0007c08c)]
    for i, words in enumerate(commands):
        struct.pack_into('>2I', ram, 0x100+i*8, *words)
    return image, bytes(ram)


def test_runtime_texture_requires_exact_stream_and_palette():
    image, ram = fixture()
    assets = runtime_ring12_indexed.regions(image, [ram])
    assert len(assets) == 1
    item = assets[0]
    assert (item['offset'], item['width'], item['height']) == (64, 32, 36)
    assert runtime_ring12_indexed.preview(image, item, {})['media'] == 'image'
    assert runtime_ring12_indexed.preview(image, item, {'palette_format': 'ia16'})['media'] == 'image'
    damaged = bytearray(image)
    damaged[item['palette_offset']] ^= 1
    with pytest.raises(formats.AssetError):
        runtime_ring12_indexed.preview(bytes(damaged), item, {})
    assert not runtime_ring12_indexed.regions(bytes(damaged), [ram])


def test_runtime_texture_rejects_bad_header_and_missing_tlut():
    image, ram = fixture()
    damaged = bytearray(image)
    damaged[68] = 1
    assert not runtime_ring12_indexed.regions(bytes(damaged), [ram])
    changed = bytearray(ram)
    changed[0x100] = 0
    assert not runtime_ring12_indexed.regions(image, [bytes(changed)])
    changed = bytearray(ram)
    changed[0x100+4*8+4] = 6  # TLUT and palette load refer to different tiles.
    assert not runtime_ring12_indexed.regions(image, [bytes(changed)])


def test_runtime_texture_rejects_ambiguous_record():
    image, ram = fixture()
    asset = runtime_ring12_indexed.regions(image, [ram])[0]
    record = image[asset['offset']:asset['offset']+asset['size']]
    assert not runtime_ring12_indexed.regions(image+record, [ram])


def test_runtime_texture_rejects_changed_pixels_and_segmented_pointer():
    image, ram = fixture()
    changed = bytearray(ram)
    changed[0x1000+200] ^= 1
    assert not runtime_ring12_indexed.regions(image, [bytes(changed)])
    changed = bytearray(ram)
    struct.pack_into('>I', changed, 0x100+6*8+4, 0x06001000)
    assert not runtime_ring12_indexed.regions(image, [bytes(changed)])


def test_runtime_texture_honors_cancellation():
    image, ram = fixture()
    def stop():
        raise RuntimeError('Stopped')
    with pytest.raises(RuntimeError, match='Stopped'):
        runtime_ring12_indexed.regions(image, [ram], check=stop)


def test_ci4_texture_accepts_zero_alignment_and_rejects_nonzero_padding():
    _, base = fixture()
    ram = bytearray(base)
    pixels = bytes((i*37+i//16) & 255 for i in range(32*24//2))
    palette = bytes((i*13+i//2) & 255 for i in range(32))
    ram[0x1000:0x1000+len(pixels)] = pixels
    ram[0x1600:0x1620] = palette
    struct.pack_into('>I', ram, 0x100+4*8+4, 0x0703c000)
    struct.pack_into('>I', ram, 0x100+9*8+4, 0x070bf400)
    struct.pack_into('>I', ram, 0x100+11*8, 0xf5400400)
    struct.pack_into('>I', ram, 0x100+12*8+4, 0x0007c05c)
    packed = b''.join(b'\xff'+pixels[i:i+8] for i in range(0, len(pixels), 8))
    packed += bytes(-len(packed) % 8 + 8)
    header = struct.pack('>HHI', (len(pixels)+8)//8, len(packed)//8, 0)
    image = bytes(64)+header+packed+palette
    assets = runtime_ring12_indexed.regions(image, [bytes(ram)])
    assert len(assets) == 1 and assets[0]['format'] == 'ci4'
    assert runtime_ring12_indexed.preview(image, assets[0], {})['media'] == 'image'
    changed = bytearray(image)
    changed[64+8+len(packed)-1] = 1
    assert not runtime_ring12_indexed.regions(bytes(changed), [bytes(ram)])
