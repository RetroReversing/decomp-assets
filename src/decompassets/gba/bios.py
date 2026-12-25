"""Streams the console's own BIOS unpacks: LZ77 (0x10) and run lengths (0x30).

Both start with a word: the type in the low byte and the unpacked size above it. A stream is accepted when a word in
the image points at it, it unpacks to exactly that size and takes less room packed, and zeros fill it up to a word. Run
lengths can't fail to unpack, so they must also be as an encoder writes them: no literal block hides a run, and a
shorter block than the longest is never followed by more of the same.

What a stream holds isn't written down. When it looks like a picture (pictures.py), that is listed beside it as
`tentative`; the stream itself is `validated`.

Some games pack their stage tiles with run lengths whose size has its bytes the other way round, for an unpacker of
their own (tile_stages.py): `run_lengths` reads those too.
"""
from __future__ import annotations

import re
import struct

from .. import formats
from . import loads, pictures

LAYOUT, IMAGE = 'gba-bios-stream', 'gba-bios-picture'
MAX_SIZE, MAX_TOTAL, MAX_STREAMS = 0x40000, 1 << 26, 16384


def lz77(data, start, limit=MAX_SIZE):
    """(bytes, end) of the LZ77 stream at `start`, or None."""
    if start+8 > len(data) or data[start] != 0x10:
        return None
    size = int.from_bytes(data[start+1:start+4], 'little')
    if not 0 < size <= limit:
        return None
    out, at, end = bytearray(), start+4, len(data)
    while len(out) < size:
        if at >= end:
            return None
        flags = data[at]
        at += 1
        if not flags:
            taken = min(8, size-len(out))
            if at+taken > end:
                return None
            out += data[at:at+taken]
            at += taken
            continue
        for bit in range(7, -1, -1):
            if len(out) >= size:
                break
            if flags >> bit & 1:
                if at+2 > end:
                    return None
                length, back = (data[at] >> 4)+3, ((data[at] & 15) << 8 | data[at+1])+1
                at += 2
                if back > len(out):
                    return None
                if back >= length:
                    out += out[-back:len(out)-back+length]
                else:
                    piece = bytes(out[-back:])
                    out += (piece*(length//back+1))[:length]
            else:
                if at >= end:
                    return None
                out.append(data[at])
                at += 1
    # The last copy may run past the size: the BIOS stops there.
    return bytes(out[:size]), at


def run_lengths(data, start, limit=MAX_SIZE, *, order='little', strict=False):
    """(bytes, end) of the run-length stream at `start`, or None. `strict` wants it as an encoder writes it."""
    if start+6 > len(data) or data[start] != 0x30:
        return None
    size = int.from_bytes(data[start+1:start+4], order)
    if not 0 < size <= limit:
        return None
    out, at, last = bytearray(), start+4, None
    while len(out) < size:
        if at+2 > len(data):
            return None
        flag = data[at]
        if flag & 0x80:
            length, value = (flag & 0x7f)+3, data[at+1]
            if strict and last == value:
                return None
            out += bytes((value,))*length
            last = value if length < 130 else None
            at += 2
        else:
            length = flag+1
            piece = data[at+1:at+1+length]
            if len(piece) != length or strict and re.search(rb'(.)\1\1\1', piece, re.S):
                return None
            out += piece
            last = None
            at += 1+length
    return (bytes(out), at) if len(out) == size else None


def targets(image):
    """Offsets of every word boundary that a word of the image points at, in order."""
    found = set()
    for match in re.finditer(rb'[\x08\x09]', image[3::4]):
        value = struct.unpack_from('<I', image, 4*match.start())[0]-loads.ROM
        if value < len(image) and value % 4 == 0:
            found.add(value)
    return sorted(found)


def find(image, *, check=lambda: None):
    """{start: (codec, unpacked bytes, end)} for every stream something points at."""
    found, total, reached = {}, 0, 0
    for start in targets(image):
        if start < reached or image[start] not in (0x10, 0x30):
            continue
        check()
        codec = 'LZ77' if image[start] == 0x10 else 'run-length'
        limit = min(MAX_SIZE, MAX_TOTAL-total)
        stream = lz77(image, start, limit) if codec == 'LZ77' else run_lengths(image, start, limit, strict=True)
        if not stream:
            continue
        data, end = stream
        if len(data) < 32 or len(data) % 2 or end-start >= len(data) or any(image[end:end+3 & ~3]):
            continue
        found[start] = (codec, *stream)
        total += len(stream[0])
        reached = stream[1]
        if len(found) >= MAX_STREAMS:
            break
    return found


def regions(image, streams, copies, *, skip=(), check=lambda: None):
    """The streams, and the pictures they likely hold. `skip` are starts that another recogniser named."""
    result, shown = [], {}
    goes, used = {c['source']: c['target'] for c in copies}, pictures.readers(image, streams)
    for start, (codec, data, end) in streams.items():
        if start in skip:
            continue
        check()
        said = f'It unpacks to exactly the {len(data):,} bytes its header states, and the game points at it.'
        result.append(dict(offset=start, size=end-start, expanded_size=len(data), kind='compressed', layout=LAYOUT,
                           confidence='validated', label=f'BIOS {codec} stream ({len(data):,} bytes)', reason=said))
        target = goes.get(start)
        look = pictures.shape(data, loaded=target is not None) if target is None or target >= loads.VIDEO else None
        if not look:
            continue
        found = pictures.region(start, end-start, look, pictures.palettes_with(used[start], copies, target), said)
        # Frames of one animation often come from a list, not from the code that loads their colours.
        alike = (look['width'], look['height'], look['depth'], look['tiled'])
        if found['colours']:
            shown[alike] = found['colours']
        elif alike in shown:
            found.update(colours=shown[alike], palettes=len(shown[alike]))
        result.append(dict(found, layout=IMAGE, expanded_size=len(data)))
    return result


def preview(image, asset, selection):
    start = asset['offset']
    stream = (lz77 if image[start] == 0x10 else run_lengths)(image, start)
    if not stream or len(stream[0]) != asset['expanded_size']:
        raise formats.AssetError('The stream no longer unpacks. Scan ROM Explorer again.')
    return pictures.render(image, stream[0], asset, selection)
