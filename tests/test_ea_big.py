import struct

from decompassets import ea_big


def archive(files, pad=16):
    """A homemade archive: files aligned to `pad`, the size field leaving the alignment out."""
    header = 16+sum(9+len(name) for name, _ in files)
    rows, body, at, gaps = b'', b'', header, 0
    for name, data in files:
        start = (at+pad-1)//pad*pad
        gaps += start-at
        body += b'\0'*(start-at)+data
        rows += struct.pack('>2I', start, len(data))+name.encode()+b'\0'
        at = start+len(data)
    return b'BIGF'+struct.pack('>3I', at-gaps, len(files), header)+rows+body


def test_every_file_is_listed_and_alignment_is_padding():
    data = bytes(8)+archive([('a.tim', b'one!!'), ('', b'two')])
    found = ea_big.regions(data)
    assert [r['kind'] for r in found] == ['container', 'padding', 'archive file', 'padding', 'archive file']
    assert [r['label'] for r in found if r['kind'] == 'archive file'] == ['big 0x8, a.tim', 'big 0x8, file 1']
    end = found[-1]['offset']+found[-1]['size']
    assert end == len(data) and found[0]['archive_size'] == len(data)-8


def test_a_magic_that_is_not_an_archive_is_refused():
    good = bytearray(archive([('a', b'x'*32), ('b', b'y'*32)]))
    wrong_size = bytearray(good)
    struct.pack_into('>I', wrong_size, 4, struct.unpack_from('>I', good, 4)[0]+1)
    wrong_header = bytearray(good)
    struct.pack_into('>I', wrong_header, 12, struct.unpack_from('>I', good, 12)[0]+1)
    for bad in (wrong_size, wrong_header, good[:-1], b'BIGF', b'BIGF'+b'\xff'*40):
        assert ea_big.regions(bytes(bad)) == []
