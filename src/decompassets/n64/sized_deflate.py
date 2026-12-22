"""Raw-deflate streams that carry their unpacked size in the word before them.

No directory is needed: a stream that ends exactly at the size its own prefix promises proves itself. Seen in a
16 MB cartridge whose level and car data are hundreds of such blocks, listed by tables of many different shapes.
"""

import zlib
from itertools import pairwise

from .. import formats

LAYOUT = 'sized-deflate-block'
_LOW = 64
_LIMIT = 4 * 1024 * 1024
_CHUNK = 8192
_FIRST = 256


def stream(image, offset):
    """(stored bytes including the size word, unpacked size) for a whole block at offset, else None."""
    if offset < 0 or offset + 6 > len(image):
        return None
    size = int.from_bytes(image[offset:offset + 4], 'big')
    # Block type 3 is reserved, so it rules a candidate out before any inflating.
    if not _LOW <= size <= _LIMIT or image[offset + 4] & 6 == 6:
        return None
    inflater, at, produced = zlib.decompressobj(-15), offset + 4, 0
    step = _FIRST
    try:
        while not inflater.eof and produced <= size and (at < len(image) or inflater.unconsumed_tail):
            chunk = inflater.unconsumed_tail + image[at:at + step]
            at, step = min(at + step, len(image)), _CHUNK
            produced += len(inflater.decompress(chunk, size + 1 - produced))
    except zlib.error:
        return None
    if not inflater.eof or produced != size:
        return None
    return at - offset - len(inflater.unused_data), size


def regions(image, *, check=lambda: None, progress=lambda _: None, **kwargs):
    result, end = [], 0
    for offset in range(0, len(image) - 8, 8):
        if not offset % 0x10000:
            check()
        if offset < end:
            continue
        if not (found := stream(image, offset)):
            continue
        stored, size = found
        end = offset + stored
        result.append(dict(offset=offset, size=stored, kind='compressed', media='metadata', layout=LAYOUT,
                           label='Raw deflate block', expanded_size=size, confidence='validated',
                           reason='The deflate stream ends at exactly the size written before it.',
                           preview_settings=dict(source='rom', format='auto', offset=offset)))
    # The bytes up to the next block's 16-byte boundary are the packer's alignment, part of this block.
    for item, following in pairwise(result):
        if following['offset'] == (item['offset'] + item['size'] + 15) & ~15:
            item['size'] = following['offset'] - item['offset']
    # One lone hit is more likely a coincidence than a game's packing format.
    return result if len(result) >= 4 else []


def preview(image, asset, selection):
    found = stream(image, asset['offset'])
    if not found:
        raise formats.AssetError('The compressed block changed. Rescan ROM Explorer.')
    return dict(media='metadata', title=asset['label'],
                fields={'Compressed bytes': found[0], 'Decompressed bytes': found[1]},
                note=asset['reason'], settings=dict(asset['preview_settings']))
