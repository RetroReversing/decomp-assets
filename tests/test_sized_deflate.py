"""Synthetic size-prefixed raw-deflate blocks."""

import struct
import zlib

from decompassets.n64 import preview, sized_deflate


def _block(data, claimed=None):
    encoder = zlib.compressobj(wbits=-15)
    packed = encoder.compress(data) + encoder.flush()
    block = struct.pack('>I', len(data) if claimed is None else claimed) + packed
    return block.ljust((len(block) + 15) & ~15, b'\0')


def test_blocks_whose_size_word_matches_are_compressed_regions():
    data = bytes(range(256)) * 64
    image = bytes(64) + b''.join(_block(data) for _ in range(4)) + bytes(64)
    items = sized_deflate.regions(image)
    assert [(item['kind'], item['expanded_size']) for item in items] == [('compressed', len(data))] * 4
    assert items[0]['offset'] == 64
    assert all(a['offset'] + a['size'] == b['offset'] for a, b in zip(items, items[1:]))
    assert preview(image, items[0], {})['fields']['Decompressed bytes'] == len(data)


def test_wrong_sizes_truncation_and_lone_hits_are_refused():
    data = bytes(range(256))
    assert sized_deflate.regions(b''.join(_block(data, claimed=255) for _ in range(4))) == []
    assert sized_deflate.regions(b''.join(_block(data, claimed=257) for _ in range(4))) == []
    assert sized_deflate.regions(_block(data) * 3) == []
    assert sized_deflate.stream(_block(data)[:40], 0) is None
