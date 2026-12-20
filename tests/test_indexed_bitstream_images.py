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


def test_file_directory_lists_every_file_and_refuses_a_table_that_does_not_add_up():
    image, _ = fixture()
    directory, *members = images.files(image)
    assert directory['layout'] == images.FILE_DIRECTORY and directory['offset'] == 0 and directory['size'] == 4+4*28
    assert directory['files'] == 3 and images.directory_preview(directory)['fields']['Files'] == 3
    assert [(m['label'], m['kind'], m['member_storage']) for m in members] == [
        ('screen.pal', 'data', 'stored'), ('screen.pic', 'compressed', 'packed'), ('tail.bin', 'data', 'stored')]
    assert members[0]['offset'] == directory['size'] and members[-1]['offset']+members[-1]['size'] == len(image)
    assert members[1]['expanded_size'] == 256*300 and 'preview_settings' not in members[1]
    # A raw file that is not as long as the gap to the next file breaks the table.
    changed = bytearray(image)
    struct.pack_into('>I', changed, 4+28+24, 1000)
    assert not images.files(bytes(changed))
    # So does a packed file that no longer decodes to its listed size.
    changed = bytearray(image)
    struct.pack_into('>I', changed, 4+2*28+24, 256*300+1)
    assert not images.files(bytes(changed))


def test_file_directory_paths_follow_its_folders():
    def record(name, kind, offset, size):
        return name.encode().ljust(19, b'\0')+bytes([kind])+struct.pack('>II', offset, size)
    start = 4+6*28
    image = struct.pack('>I', 6)+record('ROOT', 0, 2, 0)+record('', 3, 0, 0)+record('songs', 0, 4, 0)
    image += record('--------.---', 3, 0, 0)+record('a.txt', 1, start, 3)+record('b.bin', 1, start+3, 2)
    image += b'abc\x01\x02'
    _, first, second = images.files(image)
    assert (first['archive_path'], first['kind']) == ('songs/a.txt', 'strings')
    assert (second['archive_path'], second['kind']) == ('songs/b.bin', 'data')


def test_packed_blocks_need_a_stream_that_decodes_to_their_size():
    image, _ = fixture()
    raw_size = 256*300
    start = 4+4*28+1052
    packed = image[start:-1]
    block = bytes(16)+struct.pack('>II', raw_size, raw_size+0x1000)+packed+bytes(-len(packed) % 4)+b'\xff'*8
    asset, = images.packed_blocks(block)
    assert (asset['offset'], asset['expanded_size'], asset['memory_size']) == (16, raw_size, raw_size+0x1000)
    assert asset['size'] == 8+(len(packed)+3)//4*4
    assert images.directory_preview(asset)['fields']['Memory bytes'] == raw_size+0x1000
    wrong = bytes(16)+struct.pack('>II', raw_size-1, raw_size+0x1000)+packed
    assert not images.packed_blocks(wrong)
    # The memory size can't be smaller than the decoded bytes.
    assert not images.packed_blocks(bytes(16)+struct.pack('>II', raw_size, raw_size-1)+packed)
