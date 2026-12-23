import struct

from decompassets import mpeg_video


def code(value):
    return b'\x00\x00\x01' + bytes([value])


def movie(width=240, height=120, rate=5, end=True):
    header = bytes([width >> 4, (width & 15) << 4 | height >> 8, height & 255, 1 << 4 | rate, 0, 0, 0x60, 0])
    body = code(0xB3) + header + code(0xB8) + bytes(4) + code(0) + b'\x00\x0f\xff\xf8' + code(1) + b'\x23\x45\x67' * 8
    return body + (code(0xB7) if end else b'')


def test_a_whole_stream_is_found_with_its_extent_and_size():
    film = movie()
    image = b'\xaa' * 32 + film + b'\xaa' * 32
    [found] = mpeg_video.regions(image)
    assert (found['offset'], found['size'], found['confidence']) == (32, len(film), 'validated')
    assert found['resource_fields']['width'] == 240 and found['resource_fields']['pictures'] == 1


def test_streams_without_an_end_with_foreign_codes_or_a_bad_header_are_refused():
    assert not mpeg_video.regions(movie(end=False))
    assert not mpeg_video.regions(movie(width=0))
    assert not mpeg_video.regions(movie(rate=0))
    assert not mpeg_video.regions(movie()[:-4] + code(0xBA) + code(0xB7))
    assert not mpeg_video.regions(struct.pack('>I', 0x1B3) + bytes(64) + code(0xB7))
