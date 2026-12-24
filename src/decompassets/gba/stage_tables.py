"""Two small files an archive keeps for each stage, known by their structure alone.

A height map is the stage's height in 8-pixel rows, then an offset for every 8-pixel column to that column's list:
four bytes a segment (the row it starts on, flags, two depths) up to 0xff. Flag 1 is a wall, else
floor; without flag 2 there is nothing to stand on. The offsets end where the first list starts, and the lists fill
the rest of the file.

A demo is a random seed, then pairs of halfwords (the buttons held, for how many frames) up to 0xffff. No pair holds
left and right, or up and down, together.
"""
import struct

from .. import formats
from . import canvas

HEIGHTS, DEMO = 'gba-height-map', 'gba-demo'
MIN_COLUMNS, MIN_STEPS = 16, 8
CELL = 4  # pixels a cell is drawn
KEYS = ('A', 'B', 'Select', 'Start', 'Right', 'Left', 'Up', 'Down', 'R', 'L')
OPPOSITE = (0x30, 0xc0)


def columns(data):
    """(rows, [[(row, flags, near, far)]]) of a height map, or None."""
    if len(data) < 4+2*MIN_COLUMNS:
        return None
    rows, first = struct.unpack_from('<2H', data)
    if not 0 < rows < 0xff:
        return None
    offsets, lowest = [], len(data)
    while 2+2*len(offsets) < lowest:
        if 4+2*len(offsets) > len(data):
            return None
        offset = struct.unpack_from('<H', data, 2+2*len(offsets))[0]
        if not 2 < offset < len(data):
            return None
        offsets.append(offset)
        lowest = min(lowest, offset)
    if 2+2*len(offsets) != lowest or len(offsets) < MIN_COLUMNS:
        return None
    lists, spans = {}, []
    for offset in set(offsets):
        at, segments = offset, []
        while at < len(data) and data[at] != 0xff:
            if at+4 > len(data):
                return None
            row, flags, near, far = data[at:at+4]
            if flags > 3 or row > rows or segments and row <= segments[-1][0]:
                return None
            segments.append((row, flags, near, far))
            at += 4
        if at >= len(data):
            return None
        lists[offset] = segments
        spans.append((offset, at+1))
    # Every byte after the offsets is in a list, some of which are the end of a longer one; the archive pads the file
    # to a word.
    reached = lowest
    for low, high in sorted(spans):
        if low > reached:
            return None
        reached = max(reached, high)
    if len(data)-reached > 3 or not any(lists.values()):
        return None
    return rows, [lists[offset] for offset in offsets]


def steps(data):
    """(seed, [(buttons, frames)]) of a demo, or None."""
    if len(data) < 8+4*MIN_STEPS or len(data) % 4:
        return None
    pairs = list(struct.iter_unpack('<2H', data[4:]))
    if pairs[-1][0] != 0xffff:
        return None
    pairs.pop()
    if any(keys > 0x3ff or not frames or any(keys & both == both for both in OPPOSITE) for keys, frames in pairs):
        return None
    if not any(keys for keys, _ in pairs) or any(a[0] == b[0] for a, b in zip(pairs, pairs[1:])):
        return None
    return struct.unpack_from('<I', data)[0], pairs


def regions(image, start, size, name):
    """The height map or demo filling image[start:start+size], or []."""
    data = bytes(image[start:start+size])
    common = dict(offset=start, size=size, archive_path=name, confidence='validated')
    if found := columns(data):
        rows, lists = found
        return [dict(common, kind='collision', layout=HEIGHTS, frames=1, palettes=1,
                     label=f'{name}, height map ({len(lists)*8:,} by {rows*8} pixels)',
                     preview_settings=canvas.shown(start, width=len(lists)*CELL, height=rows*CELL,
                                                   display_format='height map'),
                     reason=f'{len(lists)} column offsets lead to ordered lists of floor and wall that fill the file.')]
    if found := steps(data):
        frames = sum(count for _, count in found[1])
        return [dict(common, kind='demo', layout=DEMO, media='metadata',
                     label=f'{name}, recorded demo ({frames/60:.1f} seconds)', preview_settings=canvas.shown(start),
                     reason='Pairs of possible button presses and durations up to an end mark that closes the file.')]
    return []


def preview(image, asset, selection):
    data = bytes(image[asset['offset']:asset['offset']+asset['size']])
    if asset['layout'] == DEMO:
        found = steps(data)
        if not found:
            raise formats.AssetError('The demo changed. Scan ROM Explorer again.')
        rows, at = [], 0
        for keys, frames in found[1]:
            held = ' + '.join(name for bit, name in enumerate(KEYS) if keys >> bit & 1) or 'nothing'
            rows.append(dict(buttons=held, frames=frames, from_second=round(at/60, 2)))
            at += frames
        return canvas.table(asset, 'Buttons held', ['from_second', 'buttons', 'frames'], rows, selection,
                            fields={'Random seed': found[0], 'Frames': at, 'Seconds': round(at/60, 1)})
    found = columns(data)
    if not found:
        raise formats.AssetError('The height map changed. Scan ROM Explorer again.')
    rows, lists = found
    empty, picture = bytes((24, 24, 32, 255)), []
    for segments in lists:
        cells = [empty]*rows
        for (row, flags, _, far), (after, *_) in zip(segments, [*segments[1:], (rows,)]):
            if not flags & 2:
                colour = empty
            else:
                light = 110+min(far, 72)*2
                colour = bytes((light, light*5//8, light*3//8, 255) if flags & 1 else (light//3, light, light//2, 255))
            cells[row:after] = [colour]*(min(after, rows)-row)
        picture.append(cells)
    lines = [b''.join(cells[row]*CELL for cells in picture)*CELL for row in range(rows)]
    return canvas.png(len(lists)*CELL, rows*CELL, b''.join(lines),
                      'Green is floor, brown is wall and dark is nothing to stand on; lighter is a larger depth. '
                      'One cell is 8 by 8 pixels of the level.')
