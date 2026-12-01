import struct

import pytest

from decompassets import formats
from decompassets.n64 import indexed_bitstream_images as images


def fixture():
    raw = bytes(range(256))*300
    bits = '00001001'+'00001000'
    bits += ''.join('1'+format(x, '08b') for x in range(256))
    remaining = len(raw)-256
    while remaining:
        count = min(258, remaining)
        if count < 3:
            bits += ''.join('1'+format(raw[len(raw)-remaining+i], '08b') for i in range(count))
        else:
            bits += '0'+format(256, '09b')+format(count-3, '08b')
        remaining -= count
    bits += '0'+'0'*9
    bits += '0'*(-len(bits) % 8)
    packed = int(bits, 2).to_bytes(len(bits)//8, 'big')
    palette = b'RIFF'+struct.pack('<I', 1044)+b'PAL data'+struct.pack('<IHH', 1028, 0x300, 256)
    palette += b''.join(bytes((i, 255-i, i//2, 0)) for i in range(256))+bytes(4)
    start = 4+4*28
    def record(name, kind, offset, size):
        return name.encode().ljust(19, b'\0')+bytes([kind])+struct.pack('>II', offset, size)
    image = struct.pack('>I', 4)+record('ROOT', 0, 0, 0)
    image += record('screen.pal', 1, start, len(palette))
    image += record('screen.pic', 2, start+len(palette), len(raw))
    image += record('tail.bin', 1, start+len(palette)+len(packed), 1)
    image += palette+packed+b'\0'
    return image, b'prefix'+raw+b'suffix'


def test_captured_indexed_image_and_preview():
    image, ram = fixture()
    assert len(list(images.directories(image))) == 1
    asset, = images.regions(image, [ram])
    assert images.preview(image, asset, {})['details']['width'] == 320
    changed = bytearray(image)
    changed[asset['offset']+3] ^= 1
    with pytest.raises(formats.AssetError):
        images.preview(bytes(changed), asset, {})


def test_invalid_input_and_unobserved_frames_are_rejected():
    image, ram = fixture()
    assert images.unpack(b'\x00\x08', 20) is None
    assert not images.regions(image, [ram[:100]])
    assert not images.regions(image, [ram+ram])
    changed = bytearray(image)
    struct.pack_into('>I', changed, 0, 5000)
    assert not list(images.directories(bytes(changed)))


def test_complete_directory_image_and_palette_can_be_previewed_without_a_capture():
    image, _ = fixture()
    asset, = images.regions(image, [], require_capture=False)
    assert asset['confidence'] == 'inferred' and 'Dimensions are inferred' in asset['reason']
    assert images.preview(image, asset, {})['details']['width'] == 320
    assert not images.regions(image[:-20], [], require_capture=False)
    changed = bytearray(image)
    changed[4+28+len('screen.')] = ord('x')  # The palette name no longer matches the image.
    assert not images.regions(bytes(changed), [], require_capture=False)


def test_general_n64_scan_exposes_directory_image_without_runtime_capture():
    from decompassets import n64

    image, _ = fixture()
    assets = n64.regions(image)
    assert any(a.get('layout') == images.LAYOUT for a in assets)
