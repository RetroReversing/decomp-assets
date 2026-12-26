"""The variables with a starting value: what the start-up code copies from the cartridge into RAM before the game runs.

The code at the entry point states where they are, where they go and where they end, so they are found by reading it:
an ARM loop of `ldr rA, [rB], #4` and `str rA, [rC], #4` until rC reaches the end. Their starting values also say
what a pointer kept in RAM points at, which `uses` needs to follow the code through one.
"""
from __future__ import annotations

import struct
from bisect import bisect_right

ROM = 0x08000000
RAM = ((0x02000000, 0x02040000), (0x03000000, 0x03008000))
REACH = 0x400  # bytes of start-up code to read
LAYOUT = 'gba-startup-data'


def _rotated(op):
    turn = (op >> 8 & 15)*2
    value = op & 0xff
    return (value >> turn | value << 32-turn) & 0xffffffff if turn else value


def copies(image):
    """[(offset in the image, address in RAM, size)] that the start-up code states, by address."""
    size = len(image)
    if size < 0xc4 or image[3] != 0xea:
        return []
    jump = struct.unpack_from('<I', image)[0] & 0xffffff
    start = 8+4*(jump-(1 << 24) if jump >> 23 else jump)
    if not 0xc0 <= start < size-3:
        return []
    regs, loaded, stores, compares = [None]*16, {}, [], []
    for at in range(start, min(start+REACH, size-3), 4):
        op = struct.unpack_from('<I', image, at)[0]
        d, n = op >> 12 & 15, op >> 16 & 15
        if op & 0x0f7f0000 == 0x051f0000:  # ldr rD, [pc, #n]
            literal = at+8+(op & 0xfff)*(1 if op & 0x800000 else -1)
            regs[d] = struct.unpack_from('<I', image, literal)[0] if 0 <= literal <= size-4 else None
        elif op & 0x0fef0000 == 0x03a00000:  # mov rD, #n
            regs[d] = _rotated(op)
        elif op & 0x0ff00fff == 0x04900004:  # ldr rD, [rN], #4
            loaded[d] = regs[n]
        elif op & 0x0ff00fff == 0x04800004 and d in loaded:  # str rD, [rN], #4
            stores.append((at, loaded.pop(d), n, regs[n]))
        elif op & 0x0ff0fff0 == 0x01500000:  # cmp rN, rM
            compares += [(at, n, regs[op & 15]), (at, op & 15, regs[n])]
    result = set()
    for at, source, reg, to in stores:
        # The loop compares where it writes with the end, before the copy or after it.
        near = [(abs(place-at), end) for place, other, end in compares if other == reg and abs(place-at) <= 16]
        end = min(near, key=lambda pair: pair[0], default=(0, None))[1]
        if None in (source, to, end) or not ROM+0xc0 <= source < ROM+size:
            continue
        if any(low <= to < end <= high for low, high in RAM) and source-ROM+end-to <= size:
            result.add((source-ROM, to, end-to))
    return sorted(result, key=lambda c: c[1])


class Memory:
    """RAM as the start-up code leaves it."""

    def __init__(self, image):
        self.copies = copies(image)
        self._places = [to for _, to, _ in self.copies]

    def offset(self, address):
        """Where in the image the starting value of `address` is, or None."""
        at = bisect_right(self._places, address)-1
        if at < 0:
            return None
        source, to, size = self.copies[at]
        return source+address-to if address < to+size else None


def regions(memory):
    return [dict(offset=source, size=size, kind='data', layout=LAYOUT, confidence='validated',
                 label=f'Starting values of the variables at {to:#010x}',
                 reason=f'The start-up code copies exactly these {size:,} bytes to {to:#010x}.')
            for source, to, size in memory.copies]
