"""Animated sprites, each kept as one block: a header, its animation tables, then frames of 4bpp tiles.

Eight words open it: how many frames; bytes for the width and height in pixels, the power of two of a frame's size in
bytes and a shape code; how many animations; a word not read here; where the frames start; the animations again;
where their steps start; and where the frames start again. The frames start right after the animation tables
(0x20 + 20 bytes an animation), and a block ends with its last frame, where the next one may start. A frame's tiles
are stored row by row. Nothing in the block names its colours.

The header is what proves one: every offset follows from the number of animations, and the frame size from the width
and height.
"""
from __future__ import annotations

import re
import struct

from .. import formats
from . import canvas

SPRITE = 'gba-animated-sprite'
HEADER = 32
SIDES = (8, 16, 32, 64)
MAX_ANIMATIONS, MAX_FRAMES = 256, 4096
ACROSS = 8  # frames in a row of the sheet
# Width, height, the power of two, the shape and a small animation count, four bytes into the header.
SHAPE = re.compile(rb'(?=[\x08\x10\x20\x40]{2}[\x05-\x0b].[\x01-\xff]\0\0\0)', re.S)


def read(image, at):
    """dict(frames, width, height, animations, data, size) of the sprite at `at`, or None."""
    if at < 0 or at % 4 or at+HEADER > len(image):
        return None
    frames, width, height, power, _, animations, _, data, again, steps, data_again = struct.unpack_from(
        '<I4B6I', image, at)
    if (width not in SIDES or height not in SIDES or 1 << power != width*height//2
            or not 1 <= animations <= MAX_ANIMATIONS or again != animations or data != HEADER+20*animations
            or data_again != data or steps != HEADER+8*animations or not 1 <= frames <= MAX_FRAMES):
        return None
    size = data+frames*(1 << power)
    if at+size > len(image):
        return None
    return dict(frames=frames, width=width, height=height, animations=animations, data=data, size=size)


def present(image):
    """Whether there is any sprite at all."""
    return any(read(image, match.start()-4) for match in SHAPE.finditer(image))


def regions(image, *, palettes=(), check=lambda: None):
    """Every sprite, with the 16-colour banks of `palettes` (offsets of 256 colours) to draw it in."""
    result, end = [], 0
    banks = [at+bank*32 for at in palettes for bank in range(16)]
    for number, match in enumerate(SHAPE.finditer(image)):
        if number % 4096 == 0:
            check()
        at = match.start()-4
        if at < end or not (sprite := read(image, at)):
            continue
        end = at+sprite['size']
        width, height, frames = sprite['width'], sprite['height'], sprite['frames']
        across = min(frames, ACROSS)
        result.append(dict(
            offset=at, size=sprite['size'], kind='image', layout=SPRITE, confidence='validated',
            label=f"Sprite, {width} by {height} ({frames} frames, {sprite['animations']} animations)",
            colours=banks, palettes=1+len(banks), frames=1,
            preview_settings=canvas.shown(at, width=across*width, height=-(-frames//across)*height,
                                          display_format='4bpp'),
            reason='Its offsets follow from its animation count and its frames are the size its width and height give.'))
    return result


def preview(image, asset, selection):
    sprite = read(image, asset['offset'])
    if not sprite:
        raise formats.AssetError('The sprite changed. Scan ROM Explorer again.')
    banks = asset.get('colours') or []
    number = canvas.choice(selection, 'palette', len(banks)+1)
    if number:
        colours = canvas.colours(image[banks[number-1]:banks[number-1]+32])
        note = f'Its frames in palette {number} of {len(banks)}; nothing in the sprite says which is its own.'
    else:
        colours = canvas.greys(16)
        note = 'Its frames as greys: nothing in the sprite says which palette it uses. Choose one to try it.'
    width, height = sprite['width']//8, sprite['height']//8
    step = width*height*32
    start = asset['offset']+sprite['data']
    across = min(sprite['frames'], ACROSS)
    rows = min(-(-sprite['frames']//across), formats.MAX_PIXELS//(across*width*height*64))
    lines = []
    for row in range(rows):
        cells = []
        for n in range(row*across, (row+1)*across):
            data = image[start+n*step:start+(n+1)*step] if n < sprite['frames'] else b''
            cells.append([canvas.tile(data, t, colours) for t in range(width*height)])
        lines += [b''.join(cell[y*width+x][line] for cell in cells for x in range(width))
                  for y in range(height) for line in range(8)]
    return canvas.png(across*width*8, rows*height*8, b''.join(lines), note)
