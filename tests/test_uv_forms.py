import struct

from decompassets.n64 import uv_forms


def form(chunks):
    body = b'UVTR'+b''.join(tag+struct.pack('>I', len(data))+data for tag, data in chunks)
    return b'FORM'+struct.pack('>I', len(body))+body


def test_a_form_is_claimed_only_when_its_chunks_fill_it():
    good = form([(b'PAD ', bytes(4)), (b'COMM', b'\x11'*16)])
    row, = uv_forms.regions(good)
    assert (row['offset'], row['size'], row['kind']) == (0, len(good), 'container')
    short = bytearray(good)
    struct.pack_into('>I', short, 4, len(good))
    assert not uv_forms.regions(bytes(short)+bytes(8))
