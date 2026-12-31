"""Raw animation frames the program copies to one fixed RAM address and finds through a table of frame pointers.

Nothing in the pixels says what they are, but the program does: a call copies a cartridge range, given as constants,
to a RAM address; a table in the program points at equal steps through exactly that RAM range; and a display list
draws a tile of exactly one step from the start of a segment, which the program points at the current frame.
"""

import re
import struct

from .. import formats
from . import display_lists

LAYOUT = 'loaded-frame-table'
MIN_FRAMES = 3
MAX_FRAMES = 256
MIN_STEP = 256
_RAM = range(0x80000400, 0x80800000)
_SETTIMG = re.compile(rb'\xfd[\x00-\xff]\x00[\x00-\xff][\x01-\x0f]\x00\x00\x00', re.S)


def _programs(image, context):
    for segment in context.get('segments', ()):
        start, end = segment['rom_start'], min(segment['rom_end'], len(image))
        if segment.get('vram') is not None and not start % 4 and start < end:
            yield start, end - (end - start) % 4, segment['vram']


def _tables(image, programs, check):
    """(first pointer, step, count) for each longest run of evenly spaced pointers to RAM outside the program."""
    found = set()
    for start, end, _ in programs:
        check()
        words = struct.unpack(f'>{(end - start) // 4}I', image[start:end])
        index, last = 0, len(words) - MIN_FRAMES
        while index <= last:
            first = words[index]
            step = words[index + 1] - first
            if first not in _RAM or step < MIN_STEP or step % 8 or first % 8:
                index += 1
                continue
            stop = index + 2
            while stop < len(words) and words[stop] - words[stop - 1] == step:
                stop += 1
            count = stop - index
            if (MIN_FRAMES <= count <= MAX_FRAMES and first + step * count <= _RAM.stop
                    and not any(vram < first + step * count and first < vram + hi - lo for lo, hi, vram in programs)):
                found.add((first, step, count))
            index = stop - 1
    return found


def _loads(image, context, destinations, check):
    """(destination, size, cartridge offset) for calls whose first arguments are those constants, in any order."""
    read = context['read_code']
    # A `lui` of the address's upper half: its low half is signed, so the half above is possible too.
    halves = {struct.pack('>H', half) for address, _ in destinations for half in (address >> 16, (address >> 16) + 1)}
    found = set()
    for fn in context.get('functions', ()):
        start, size = fn.get('rom_offset'), fn.get('size') or 0
        if start is None or not 16 <= size <= 0x8000 or not 0 <= start <= len(image) - size:
            continue
        code = image[start:start + size]
        if not any(half in code for half in halves):
            continue
        check()
        for event in read(fn['vram'], code, gp=context.get('gp', 0), check=check)['events']:
            if event['kind'] != 'call':
                continue
            values = [value['value'] for value in event['args'][:4] if value and value['kind'] == 'constant']
            for address, length in destinations:
                if address in values and length in values:
                    found.update((address, length, offset) for offset in values
                                 if offset != length and 0x1000 <= offset <= len(image) - length and not offset % 2)
    return found


def _shapes(image, programs, check):
    """{bytes: {(format, width, height)}} of the unindexed tiles drawn from the very start of a segment."""
    shapes = {}
    for start, end, _ in programs:
        check()
        for match in _SETTIMG.finditer(image, start, end):
            if (match.start() - start) % 4:
                continue
            for tile in display_lists._textures(image[:end], dict(start=match.start(), end=match.start() + 8)):
                if (tile['space'] != 0x80 and not tile['address'] and tile['at'] == match.start()
                        and 'palette_address' not in tile and tile['fmt'] not in ('ci4', 'ci8')
                        and not tile['swapped']):
                    shapes.setdefault(tile['bytes'], set()).add((tile['fmt'], tile['width'], tile['height']))
    return shapes


def regions(image, *, context=None, check=lambda: None, progress=lambda _: None):
    context = context or {}
    if not context.get('read_code'):
        return []
    programs = list(_programs(image, context))
    tables = {(first, step * count): (step, count) for first, step, count in _tables(image, programs, check)}
    loads = _loads(image, context, tables, check) if tables else ()
    if not loads:
        return []
    shapes, result = _shapes(image, programs, check), []
    for address, size, offset in sorted(loads, key=lambda load: load[2]):
        step, count = tables[address, size]
        drawn = shapes.get(step, ())
        if len(drawn) != 1:  # no tile of this size, or more than one way to read it
            continue
        (fmt, width, height), = drawn
        result.append(dict(
            offset=offset, size=size, kind='image', media='image', layout=LAYOUT, confidence='tentative',
            label=f'{display_lists.NAMES[fmt]} {width}×{height} animation', format=fmt, width=width, height=height,
            frames=count, palettes=1, frame_size=step, levels=[dict(width=width, height=height, offset=0)],
            reason=f'The program copies exactly this range to RAM, where a table points at its {count} frames. '
                   'The one tile of a frame\'s size its display lists draw from a segment gives the format.',
            preview_settings=dict(source='rom', format='auto', offset=offset)))
    return result


def preview(image, asset, selection):
    frame = formats.integer(selection.get('frame', 0), 'Frame', 0, asset['frames'] - 1)
    result = formats.preview(image, dict(format=asset['format'], width=asset['width'], height=asset['height'],
                                         offset=asset['offset'] + frame * asset['frame_size']))
    result['details'].update(frame=frame, frames=asset['frames'], note=asset['reason'])
    result['settings'] = dict(asset['preview_settings'], frame=frame, palette=0, mip=0)
    return result
