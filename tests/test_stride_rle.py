"""Terminated stride/RLE streams must stay bounded and reproduce all commands."""

from decompassets.n64.stride_rle import decode


def test_literals_row_and_near_backrefs_stride_and_repeats():
    stream = bytes([0xa7])+b'ABCDEFGH'+bytes([0x22, 0x83, 2, 0x80, 0, 3, 0x20,
                                            0xc1, 0x7f, 0xd1, 0xe0, 0xf1, 0xff])
    decoded, used = decode(stream)
    assert decoded == b'ABCDEFGHEFGFGFGG'+b'\x7f'*3+b'\0'*20
    assert used == len(stream)


def test_rejects_truncation_bad_history_missing_end_and_output_limit():
    for stream in (b'', b'\x80\x00', b'\xa3ab', b'\xc0', b'\x00', b'\x81\x00', b'\xe0',
                   b'\xa0x', b'\xff'):
        assert decode(stream) is None
    assert decode(b'\xa0x\xe0\xff', limit=16) is None
    assert decode(b'\xa0x\xff', limit=1) == (b'x', 3)


def test_all_row_modes_and_overlapping_copies():
    literal = bytes([0xaf])+b'abcdefghijklmnop'
    for index, suffix in enumerate((b'opo', b'nop', b'mno', b'lmn', b'klm', b'jkl', b'ijk', b'hij')):
        result = decode(literal+bytes([index << 4 | 2, 0xff]))
        assert result is not None
        assert result[0] == b'abcdefghijklmnop'+suffix
    assert decode(b'\xa0x\x83\x01\xff')[0] == b'xxxxx'


def test_terminator_and_limit_reject_invalid_streams():
    assert decode(b'\xa0x\xfftrailing') == (b'x', 3)
    assert decode(b'\xa0x\x80\x00\x00\x20\xff') is None
    assert decode(b'\xa0x\xc0') is None
    assert decode(b'\xa0x\xd1\xff', limit=2) is None
    assert decode(b'\xa0x\xff', limit=0) is None


def _resource_fixture():
    import struct

    image = bytearray(0x3000)
    words = (0x3c078000, 0x24e71000, 0x000278c0, 0x00ef1821, 0x8c680004,
             0x8cf90000, 0x8c6c0008, 0x3c0b0000, 0x256b2000, 0x0c000001, 0x0c000002)
    for i, word in enumerate(words):
        struct.pack_into('>I', image, 0x100+i*4, word)
    for i in range(5):
        struct.pack_into('>I', image, 0x1000+i*4, 0x04000000+i*16)
    for i in range(4):
        image[0x2000+i*16:0x2000+i*16+3] = bytes((0xa0, 65+i, 0xff))
    context = {'functions': [{'rom_offset': 0x100, 'size': len(words)*4}],
               'segments': [{'rom_start': 0, 'rom_end': len(image), 'vram': 0x80000000}]}
    return image, context


def test_resources_require_loader_mapped_table_and_multiple_complete_streams():
    from decompassets.n64.stride_rle import resources

    image, context = _resource_fixture()
    assert [(a, size, raw) for a, size, raw in resources(image, context=context)] == [
        (0x2000+i*16, 16, bytes([65+i])) for i in range(4)]
    assert resources(image, context={}) == []
    assert resources(image, context={'functions': context['functions'], 'segments': []}) == []
    image[0x2000] = 0xff
    assert resources(image, context=context) == []


def test_resources_reject_ambiguous_table_mapping_and_nonzero_padding():
    from decompassets.n64.stride_rle import resources

    image, context = _resource_fixture()
    context['segments'].append({'rom_start': 0x100, 'rom_end': 0x2100, 'vram': 0x80000000})
    assert resources(image, context=context) == []
    context['segments'].pop()
    image[0x2003] = 1
    assert resources(image, context=context) == []
