"""Animated sprites kept as a table of pointers: the tiles of some frames, then how each is put together.

The table is a run of pointers. For each sprite it lists the tiles of its frames in order, then its definitions: one
for every frame, or a single one that all of them share. A definition is halfwords: a piece count, a width and a
height, then for each piece its tile count, the hardware's shape and size, and where it goes from the sprite's
position. The 4bpp tiles of a frame are its pieces' in order, and a definition is stored where its frame's tiles end.

So nothing has to be guessed: a piece must have exactly the tiles its shape and size make, definitions must follow
their frames, and no frame may run into the next thing the table points at.

Records elsewhere name a sprite by where its frames and its definitions start in the table, and hold the palette bank
it is drawn with. The colours are those the code loads into that bank (loads.py).
"""
from __future__ import annotations

import re
import struct
from bisect import bisect_right

from .. import formats
from . import canvas, loads
from .sprites import SIZES

LAYOUT, TABLE = 'gba-sprite-frames', 'gba-sprite-table'
MAX_PIECES, MAX_SIDE, MAX_SPRITES = 64, 256, 8192
MIN_SPRITES = 4  # in one table, so that a chance match isn't a table
BANK = 6  # bytes from the palette bank of a record to its pointer to the frames


def definition(image, start):
    """[(x, y, width, height)] of the pieces at `start`, or None. Their tiles follow each other in this order."""
    if start < 0 or start+16 > len(image):
        return None
    count, width, height = struct.unpack_from('<3H', image, start)
    if (not 0 < count <= MAX_PIECES or not 0 < width <= MAX_SIDE or not 0 < height <= MAX_SIDE
            or start+6+count*10 > len(image)):
        return None
    pieces = []
    for n in range(count):
        tiles, shape, size, x, y = struct.unpack_from('<3H2h', image, start+6+n*10)
        if shape not in SIZES or size > 3 or abs(x) > MAX_SIDE or abs(y) > MAX_SIDE:
            return None
        wide, high = SIZES[shape][size]
        if tiles != wide*high//64:
            return None
        pieces.append((x, y, wide, high))
    return pieces


def _bytes(pieces):
    return sum(w*h for _, _, w, h in pieces)//2


def _sprites(entries, defined, limit):
    """[(first frame, frame count, definition count)] by index in one table's `entries`."""
    places, found, at = sorted(set(entries)), [], 0
    while at < len(entries):
        first = at
        while at < len(entries) and entries[at] not in defined:
            at += 1
        frames, listed = at-first, at
        while at < len(entries) and entries[at] in defined:
            at += 1
        count = at-listed
        if not count or not frames or count > 1 and frames < count:
            continue
        # What comes before a table's first sprite may be other pointers: only the frames right before count.
        frames = count if count > 1 else frames
        good = 0
        for n in range(1, frames+1):
            index = listed-n
            size = _bytes(defined[entries[listed+count-n if count > 1 else listed]])
            after = bisect_right(places, entries[index])
            if entries[index]+size > (places[after] if after < len(places) else limit):
                break
            good = n
        if count > 1 and good < count or not good:
            continue
        first = listed-good
        ends = {entries[first+n]+_bytes(defined[entries[listed+(n if count > 1 else 0)]]) for n in range(good)}
        # An animation may show a frame twice and still have a definition for each time.
        if sum(entries[listed+n] in ends for n in range(count))*2 > count:
            found.append((first, good, count))
    return found


def _banks(image, wanted):
    """{(frames, definitions): palette banks} from the records that hold such a pair of places in the table."""
    found = {pair: [] for pair in wanted}
    for match in re.finditer(rb'(?=[\x08\x09]{2})', image[3::4]):
        at = 4*match.start()
        first, second = struct.unpack_from('<2I', image, at)
        listed = found.get((first-loads.ROM, second-loads.ROM))
        if listed is not None and at >= BANK and image[at-BANK] < 16 and image[at-BANK] not in listed:
            listed.append(image[at-BANK])
    return found


def _by_use(image, places, start, size):
    """The palettes in order of how many different colours they give the pixels at `start`.

    Banks a game fills later hold one garish colour until then, and each stage may fill only some of them.
    """
    used = [n for n in {c for byte in set(image[start:start+size]) for c in (byte & 15, byte >> 4)} if n]
    return sorted(places, key=lambda at: -len({image[at+n*2:at+n*2+2] for n in used}))


def _bounds(definitions):
    """(left, top, width, height) that hold every definition, so an animation doesn't jump about."""
    boxes = [(x, y, x+w, y+h) for pieces in definitions for x, y, w, h in pieces]
    left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return left, top, max(b[2] for b in boxes)-left, max(b[3] for b in boxes)-top


def regions(image, copies, *, check=lambda: None):
    result, number = [], 0
    for run in re.finditer(rb'[\x08\x09]{8,}', image[3::4]):
        check()
        table, count = 4*run.start(), len(run[0])
        entries = [value-loads.ROM for value in struct.unpack_from(f'<{count}I', image, table)]
        defined = {at: pieces for at in set(entries) if at % 2 == 0 and (pieces := definition(image, at))}
        found = _sprites(entries, defined, len(image)) if len(defined) >= MIN_SPRITES else []
        if len(found) < MIN_SPRITES:
            continue
        first, last = found[0][0], sum(found[-1])
        inside = entries[first:last]
        banked = _banks(image, [(table+4*at, table+4*(at+frames)) for at, frames, _ in found])
        result.append(dict(
            offset=table+4*first, size=4*(last-first), kind='pointer table', layout=TABLE, confidence='validated',
            label=f'Sprite table ({len(found):,} sprites, {sum(f[1] for f in found):,} frames)',
            archive_path=f'sprites {table+4*first:#x}',
            reason='Each definition has the tiles its pieces need, and follows the tiles of its frame.'))
        for start, frames, listed in found:
            check()
            if number >= MAX_SPRITES:
                return result
            definitions = [entries[start+frames+n] for n in range(listed)]
            shapes = [defined[at] for at in definitions]
            pictures = entries[start:start+frames]
            _, _, width, height = _bounds(shapes)
            banks = banked[table+4*start, table+4*(start+frames)]
            colours = list(dict.fromkeys(at for bank in banks or range(16) for at in loads.bank_choices(
                copies, bank, near=(min(inside), max(inside)))))
            colours = _by_use(image, colours, pictures[0], _bytes(shapes[0]))
            name = f'Sprite {number}'
            spans = _spans([(at, at+_bytes(shapes[n if listed > 1 else 0])) for n, at in enumerate(pictures)]
                           + [(at, at+6+10*len(pieces)) for at, pieces in zip(definitions, shapes)])
            for part, (begin, end) in enumerate(spans):
                result.append(dict(
                    offset=begin, size=end-begin, kind='image', layout=LAYOUT, confidence='validated',
                    label=f"{name} ({width} by {height}, {frames:,} frame{'' if frames == 1 else 's'})"
                          + (f', part {part+1}' if part else ''),
                    archive_path=f'sprites {table+4*first:#x}/sprite {number}', frames=frames,
                    palettes=max(1, len(colours)), colours=colours, banks=banks, pictures=table+4*start,
                    definitions=listed,
                    preview_settings=canvas.shown(begin, width=width, height=height, display_format='4bpp sprite'),
                    reason=('The sprite table lists its frames and how their pieces go together; every piece has the '
                            'tiles its hardware shape and size need. '
                            + (f"A record gives it palette bank {' or '.join(map(str, banks))}." if banks
                               else 'No record says which palette bank it uses.'))))
            number += 1
    return result


def _spans(parts):
    """The (start, end) that `parts` cover, joined where they touch or leave at most the padding of a word."""
    joined = []
    for begin, end in sorted(set(parts)):
        if joined and begin <= joined[-1][1]+3:
            joined[-1][1] = max(joined[-1][1], end)
        else:
            joined.append([begin, end])
    return joined


def preview(image, asset, selection):
    frames, listed = asset['frames'], asset['definitions']
    entries = [value-loads.ROM for value in struct.unpack_from(f'<{frames+listed}I', image, asset['pictures'])]
    shapes = [definition(image, at) for at in entries[frames:]]
    if not all(shapes):
        raise formats.AssetError('The sprite changed. Scan ROM Explorer again.')
    number = canvas.choice(selection, 'frame', frames)
    left, top, width, height = _bounds(shapes)
    colours, note = canvas.chosen(image, asset, selection, 16)
    pixels = bytearray(width*height*4)
    pieces, at = shapes[number if listed > 1 else 0], entries[number]
    placed = []
    for x, y, wide, high in pieces:
        placed.append((x-left, y-top, wide, high, at))
        at += wide*high//2
    # The first piece is drawn over the later ones.
    for x, y, wide, high, at in reversed(placed):
        lines = canvas.tiles(image[at:at+wide*high//2], 4, colours, wide//8, high//8)
        for n, line in enumerate(lines):
            to = ((y+n)*width+x)*4
            for px in range(0, len(line), 4):
                if line[px+3]:
                    pixels[to+px:to+px+4] = line[px:px+4]
    return canvas.png(width, height, bytes(pixels), f'Frame {number+1} of {frames}. {note}')
