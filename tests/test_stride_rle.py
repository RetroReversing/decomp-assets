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
