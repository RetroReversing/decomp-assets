import struct

from decompassets.n64 import vertex_arrays


def vertices(count, flag=0, alpha=0xFF):
    return b''.join(struct.pack('>3hH2h4B', i*16-200, i*7, -i*3, flag, i*32, 0, 90, 80, 70, alpha) for i in range(count))


def floats(count, value=lambda i: (i % 40)*12.5-200):
    return b''.join(struct.pack('>f', value(i)) for i in range(count))


def test_a_long_run_of_vertex_records_is_found():
    image = b'\x11'*64 + vertices(40) + b'\x11'*64
    (found,) = vertex_arrays.regions(image)
    assert (found['offset'], found['size'], found['kind'], found['confidence']) == (64, 640, '3d model', 'tentative')


def test_short_flagged_transparent_and_constant_runs_are_refused():
    for data in (vertices(8), vertices(40, flag=1), vertices(40, alpha=0), struct.pack('>3hH2h4B', 1, 1, 1, 0, 0, 0, 1, 1, 1, 255)*40):
        assert vertex_arrays.regions(b'\x11'*64 + data + b'\x11'*64) == []


def test_a_float_table_is_found():
    image = b'\x11'*64 + floats(128) + b'\x11'*64
    (found,) = vertex_arrays.regions(image)
    assert (found['offset'], found['size'], found['kind']) == (64, 512, 'data')


def test_text_texels_and_repeated_words_are_not_floats():
    for data in (b'ABCDEFGHIJKLMNOP'*40, b'\x3c\x3c\x3c\x3c'*200, floats(32), bytes(1024)):
        assert vertex_arrays.regions(b'\x11'*64 + data + b'\x11'*64) == []


def test_an_unplaced_display_list_is_found():
    commands = [(0xE7000000, 0), (0xBA001402, 0), (0x04004C3F, 0x02000000)] + [(0xBF000000, 0x00020406)]*6 + [(0xB8000000, 0)]
    data = b''.join(struct.pack('>II', *c) for c in commands)
    image = b'\x11'*64 + data + b'\x11'*64
    (found,) = vertex_arrays.regions(image)
    assert (found['offset'], found['size'], found['kind']) == (64, len(data), 'data')


def test_a_short_or_shapeless_list_is_refused():
    short = b''.join(struct.pack('>II', *c) for c in [(0xE7000000, 0), (0xB8000000, 0)])
    noise = b''.join(struct.pack('>II', 0x12345678, i) for i in range(20)) + struct.pack('>II', 0xB8000000, 0)
    for data in (short, noise):
        assert vertex_arrays.regions(b'\x11'*64 + data + b'\x11'*64) == []
