"""Synthetic containers only: no cartridge bytes or extracted game code."""
import struct

import pytest

from decompassets import rnc


class Writer:
    def __init__(self):
        self.data = bytearray()
        self.bit = 16
        self.word = 0

    def put(self, value, count):
        for bit in range(count):
            if self.bit == 16:
                self.word = len(self.data)
                self.data += b'\0\0'
                self.bit = 0
            self.data[self.word + self.bit // 8] |= ((value >> bit) & 1) << (self.bit % 8)
            self.bit += 1

    def tree(self, lengths):
        self.put(len(lengths), 5)
        for length in lengths:
            self.put(length, 4)

    def container(self, output):
        payload = bytes(self.data)
        return (b'RNC\x01' + struct.pack('>IIHHBB', len(output), len(payload),
                rnc.crc16(output), rnc.crc16(payload), 0, 1) + payload)


def literal_block(output):
    n = len(output)
    symbol = n.bit_length() if n >= 2 else n
    w = Writer()
    w.put(0, 2)
    w.tree([0] * symbol + [1])
    w.tree([])
    w.tree([])
    w.put(1, 16)
    w.put(0, 1)
    if symbol >= 2:
        w.put(n - (1 << (symbol - 1)), symbol - 1)
    w.data += output
    return w.container(output)


@pytest.mark.parametrize('size', [1, 2, 3, 17, 256, 4096, 131072])
def test_literals(size):
    output = bytes(i % 251 for i in range(size))
    locations = []
    block = literal_block(output)
    assert rnc.unpack(block, literals=locations) == output
    assert len(locations) == 1
    span = locations[0]
    assert block[span.packed:span.packed + span.size] == output
    assert span.output == 0


def overlap_block():
    w = Writer()
    w.put(0, 2)
    w.tree([1, 0, 1])
    w.tree([0, 0, 1])
    w.tree([0, 0, 0, 1])
    w.put(2, 16)
    w.put(1, 1)  # literal symbol 2
    w.put(1, 1)  # literal length 3
    w.data += b'abc'
    w.put(0, 1)  # distance symbol 2
    w.put(0, 1)  # distance 2 + 1
    w.put(0, 1)  # length symbol 3
    w.put(0, 2)  # length 4 + 2
    w.put(0, 1)  # final zero-length literal
    return w.container(b'abcabcabc')


def test_overlapping_backreference():
    assert rnc.unpack(overlap_block()) == b'abcabcabc'
    assert rnc.unpack(rnc.repack_like(b'xyzxyzxyz', overlap_block())) == b'xyzxyzxyz'
    with pytest.raises(rnc.RncError):
        rnc.repack_like(b'abcabcabd', overlap_block())


@pytest.mark.parametrize('method', [1, 2])
def test_erz_uses_checked_rnc_grammar_and_bounds(method):
    from .test_rnc_shpn_images import _method2

    raw = b'bounded synthetic stream' * 3
    standard = literal_block(raw) if method == 1 else _method2(raw)
    block = b'ERZ' + standard[3:]
    assert rnc.unpack_at(b'prefix' + block, 6) == (raw, len(block))
    with pytest.raises(rnc.RncError):
        rnc.unpack_at(block[:-1], 0)
    with pytest.raises(rnc.RncError):
        rnc.unpack_at(block, 0, max_output=len(raw)-1)
    damaged = bytearray(block)
    damaged[-1] ^= 1
    with pytest.raises(rnc.RncError):
        rnc.unpack_at(damaged, 0)


def test_rejects_corruption_and_limits():
    block = literal_block(b'hello world')
    with pytest.raises(rnc.RncError, match='sizes'):
        rnc.unpack(block, max_output=3)
    with pytest.raises(rnc.RncError, match='sizes'):
        rnc.unpack(block[:-1])
    damaged = bytearray(block)
    damaged[-1] ^= 1
    with pytest.raises(rnc.RncError, match='packed checksum'):
        rnc.unpack(damaged)
    damaged = bytearray(block)
    damaged[12] ^= 1
    with pytest.raises(rnc.RncError, match='unpacked checksum'):
        rnc.unpack(damaged)


def test_template_uses_new_literals():
    original = literal_block(b'hello world')
    rebuilt = rnc.repack_like(b'other words', original)
    assert rebuilt != original
    assert rnc.unpack(rebuilt) == b'other words'
    assert rnc.repack_like(b'hello world', original) == original
    with pytest.raises(rnc.RncError, match='size'):
        rnc.repack_like(b'short', original)


def test_rebuild_uses_linked_payload_and_preserves_prefix_changes():
    block = literal_block(b'hello world')
    original = b'HEAD' + block
    analysis = original + b'other words'
    mapping = [{'rom': 4, 'analysis': len(original), 'size': 11}]
    rebuilt = rnc.rebuild_cartridge(analysis, original, mapping)
    assert rnc.unpack(rebuilt[4:]) == b'other words'
    changed = b'EDIT' + analysis[4:]
    assert rnc.rebuild_cartridge(changed, original, mapping)[:4] == b'EDIT'
    assert rnc.rebuild_cartridge(original + b'hello world', original, mapping) == original


def tail_lookahead_block():
    """An invented stream ending in one control byte, with a final match/run code."""
    raw=bytes(range(1,65));w=Writer();w.put(0,2)
    w.tree([1]+[0]*6+[1]);w.tree([1]);w.tree([1]);w.put(2,16)
    w.put(1,1);w.put(0,6);w.data+=raw
    w.put(0,1);w.put(0,1);w.put(0,1)
    assert w.data[-1]==0
    w.data=w.data[:-1]  # unused high control byte need not be stored
    return w.container(raw+raw[-1:]*2),raw+raw[-1:]*2


def test_final_control_byte_allows_prefetch_but_not_consumption_past_input():
    block,expected=tail_lookahead_block()
    assert rnc.unpack(block)==expected
    assert rnc.unpack(rnc.repack_like(expected,block))==expected
    bits=rnc._Bits(b'\x00\x00')
    assert bits.take(16)==0
    with pytest.raises(rnc.RncError,match='truncated'):bits.take(1)
    # Checksums alone must not make a physically shortened control stream valid.
    for removed in (1,2,3,8):
        shortened=bytearray(block[:-removed]);struct.pack_into('>I',shortened,8,len(shortened)-18)
        struct.pack_into('>H',shortened,14,rnc.crc16(shortened[18:]))
        with pytest.raises(rnc.RncError):rnc.unpack(shortened)
    corrupted=bytearray(block);corrupted[-1]^=1
    with pytest.raises(rnc.RncError,match='packed checksum'):rnc.unpack(corrupted)


def test_rnx_is_rnc_method_one_under_another_magic():
    raw=b'rnx synthetic stream'*4;block=b'RNX'+literal_block(raw)[3:]
    assert rnc.unpack_at(b'xx'+block,2)==(raw,len(block))
    damaged=bytearray(block);damaged[-1]^=1
    with pytest.raises(rnc.RncError):rnc.unpack_at(damaged,0)


def counted_chunked(output, chunk_bytes, tail=b''):
    """A chunked stream that counts its chunks after the sizes; `tail` is the second stream its packed size includes."""
    chunks = [literal_block(output[at:at + chunk_bytes])[18:] for at in range(0, len(output), chunk_bytes)]
    payload = b''.join(chunk + bytes(len(chunk) & 1) for chunk in chunks) + tail
    return (struct.pack(f'>4sIIHHBB{len(chunks)}H', b'RNC\x81', len(output), len(payload), len(chunks), 0,
                        len(chunks) + 1, 0, *map(len, chunks)) + payload)


@pytest.mark.parametrize('chunk_bytes', [0x1000, 0x2000])
def test_checked_chunked_takes_its_chunk_count_and_extent_from_the_header(chunk_bytes):
    output = bytes(range(256)) * 40
    stream = counted_chunked(output, chunk_bytes, tail=b'second stream')
    layout = rnc.checked_chunked(stream + b'after', 0)
    assert layout['extent'] == len(stream) and layout['size'] == len(output)
    assert rnc.unpack_chunked(stream, layout) == output
    assert rnc.checked_chunked(stream[:-1], 0) is None  # the packed size runs past the image
    miscounted = bytearray(stream)
    miscounted[16] += 1
    assert rnc.checked_chunked(bytes(miscounted), 0) is None
    damaged = bytearray(stream)
    last_start = rnc.checked_chunked(stream, 0)['chunks'][-1][0]
    damaged[last_start] ^= 0xff
    assert rnc.checked_chunked(bytes(damaged), 0) is None
