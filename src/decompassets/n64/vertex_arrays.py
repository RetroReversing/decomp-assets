"""Vertex arrays, float tables and display lists that nothing names: level data a shape alone gives away.

Games that build their display lists as they draw leave no list to say where their vertices are, and their
collision and path data is plain floats. Both are told from noise by a strict shape held over a long run, so
they are only ever 'tentative': a region a structure proves wins over them.

- A vertex array: sixteen-byte records with the flag halfword zero and an opaque alpha, at least MIN_VERTICES
  in a row, their positions near the origin and mostly different from each other.
- A float table: at least MIN_FLOATS words that are each a float of a believable size or a small whole number,
  at least half of them floats, many of those different, none of them printable text or one byte repeated (texels look like small floats).
- A display list whose file has no place in RAM: at least MIN_COMMANDS commands of known shape that run to an
  end-of-list command, with a vertex load, triangle or sync among them.
"""
from __future__ import annotations

import re
import struct

from .display_lists import _vertex_count

MIN_VERTICES = 16
MIN_FLOATS = 64
MIN_COMMANDS = 8
MAX_COORDINATE = 0x4000
_VERTICES = re.compile(rb'(?:.{6}\x00\x00.{7}\xff){%d,}' % MIN_VERTICES, re.S)
_POSITION = struct.Struct('>3h')
_WORD = struct.Struct('>I')
# A float between 2^-15 and 2^17 of either sign, or a small whole number: records mix floats with ids.
_FLOATS = re.compile(rb'(?:[\x38-\x48\xb8-\xc8\x00\xff].{3}){%d,}' % MIN_FLOATS, re.S)


def _vertex_runs(image, check):
    for index, match in enumerate(_VERTICES.finditer(image)):
        if not index & 0x3F:check()
        start, end = match.span()
        if start % 8:continue
        count = (end-start)//16
        positions = [_POSITION.unpack_from(image, start+16*i) for i in range(count)]
        if any(abs(value) > MAX_COORDINATE for position in positions for value in position):continue
        if len(set(positions)) < 8:continue
        yield start, count


def _float_runs(image, check):
    position = 0
    while match := _FLOATS.search(image, position):
        check()
        start, end = match.span()
        if start % 4:
            position = start+4-start % 4
            continue
        position = end
        words = [image[at:at+4] for at in range(start, end-3, 4)]
        values = [word for word in words if word[0] not in (0x00, 0xff)]
        odd = sum(1 for word in values if len(set(word)) == 1 or all(0x20 <= byte < 0x7f for byte in word))
        if len(set(values)) < 16 or len(values)*2 < len(words) or odd*8 > len(values):continue
        yield start, len(words)


_END = re.compile(rb'[\xb8\xdf]\x00{7}', re.S)
_PLAIN = frozenset((0xb1, 0xb4, 0xb5, 0xbb, 0xbd, 0xfc, 0xfd, 0xf5, 0xf3, 0xf4, 0xf2, 0xf0, 0xf6, 0xf7, 0xf8, 0xf9, 0xfa,
                    0xfb, 0xfe, 0xff, 0xed, 0xee, 0xef, 0xe4, 0xe5, 0xe2, 0xe3, 0xd7, 0xd9, 0xda, 0xdb, 0xdc, 0xde,
                    0x05, 0x06, 0x07))
_DRAWING = frozenset((0x01, 0x04, 0x05, 0x06, 0x07, 0xb1, 0xbf, 0xe6, 0xe7, 0xe8))


def _command(w0, w1):
    """Whether two words have the shape of one command: syncs, matrices and vertex loads are exact, the rest
    by opcode."""
    cmd = w0 >> 24
    if cmd in (0xe6, 0xe7, 0xe8):return not w0 & 0xffffff and not w1
    if cmd == 0x04:return bool(_vertex_count(w0)) or w0 >> 16 == 0x0400
    if cmd == 0x01:return bool(_vertex_count(w0)) or w0 & 0xfffc == 0x40 and w0 >> 16 & 0xfc == 0
    if cmd in (0xb6, 0xb7, 0xbf):return not w0 & 0xffffff
    if cmd in (0xb9, 0xba):return not w0 & 0xff0000
    if cmd == 0xbc:return w0 & 0xff in (0, 2, 4, 6, 8, 10, 14)
    if cmd in (0x03, 0x06):return not w0 & 0xfe0000
    return cmd in _PLAIN


def _display_lists(image, check):
    claimed = 0
    for index, match in enumerate(_END.finditer(image)):
        if not index & 0xff:check()
        end = match.end()
        if match.start() % 8:continue
        at, count, drawn = match.start(), 1, False
        while at-8 >= claimed:
            w0, w1 = struct.unpack_from('>II', image, at-8)
            if not _command(w0, w1) or w0 >> 24 in (0xb8, 0xdf):break
            drawn = drawn or w0 >> 24 in _DRAWING
            at, count = at-8, count+1
        if count >= MIN_COMMANDS and drawn:
            claimed = end
            yield at, end


def regions(image, *, check=lambda: None, progress=lambda _: None):
    """Loose vertex arrays and float tables."""
    progress(dict(phase='Looking for vertex arrays', done=0, total=2))
    found = [dict(offset=start, size=16*count, kind='3d model', confidence='tentative',
                  label=f'Vertex array ({count:,} vertices)',
                  reason=f'{count:,} sixteen-byte records in a row have a zero flag, opaque alpha and positions near '
                         'the origin, as N64 vertices do. No display list naming them was found.')
             for start, count in _vertex_runs(image, check)]
    progress(dict(phase='Looking for float tables', done=1, total=2))
    found += [dict(offset=start, size=4*count, kind='data', confidence='tentative', label=f'Float table ({count:,} words)',
                   reason=f'{count:,} words in a row are zero or floats of a believable size, many of them different. '
                          'What they mean is not established.')
              for start, count in _float_runs(image, check)]
    found += [dict(offset=start, size=end-start, kind='data', confidence='tentative',
                   label=f'Display list ({(end-start)//8:,} commands)',
                   reason='Commands of known shape run to an end-of-list command. Where the file is loaded, and so what '
                          'the list draws, is not established.')
              for start, end in _display_lists(image, check)]
    return found
