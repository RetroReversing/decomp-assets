"""What a game's code copies into palette and video memory, read from the code itself.

Colours and uncompressed tiles have no header to find them by, but the code that loads them says where they are, how
long they are and where they go. This follows Thumb functions near a palette, video memory or DMA address: constants
through registers, both ways at a branch, every case of a jump table. It keeps each copy whose source is in the
cartridge:

- the third DMA channel (source, destination, then a control word with the count),
- the BIOS calls CpuSet and CpuFastSet, and its unpackers, which give a stream's destination,
- a call of the game's own with a cartridge address and, after it, a palette address: how much it copies isn't known.

Only values the code states are used, so a copy whose source is computed at run time is not listed.
"""
from __future__ import annotations

import re
import struct
from bisect import bisect_left

ROM = 0x08000000
PALETTE, VIDEO = 0x05000000, 0x06000000
OBJ_PALETTE, OBJ_TILES = PALETTE+0x200, VIDEO+0x10000
PALETTE_END, VIDEO_END = PALETTE+0x400, VIDEO+0x18000
DMA = 0x040000d4  # the third channel's source; destination and control follow
MAX_FUNCTIONS, MAX_STEPS, MAX_TABLE = 20000, 6000, 256
MAX_VISITS = 32  # of one instruction: the cases of a switch may share their last lines
REACH = 0x1000  # a function starts at most this far before a literal it reads
# BIOS calls by number, as the two-instruction functions `swi n; bx lr`.
CALLS = {0x0b: 'CpuSet', 0x0c: 'CpuFastSet', 0x11: 'LZ77', 0x12: 'LZ77', 0x14: 'RL', 0x15: 'RL'}
# 0x05000000 made in a register: movs rD, #0xA0, then lsls rD, rS, #19 soon after.
MADE = re.compile(rb'(?=\xa0[\x20-\x27](?:..){0,6}?[\xc0-\xff]\x04)', re.S)


def rom_offset(value, size):
    """The offset in the image that a pointer word names, or None."""
    return value-ROM if value is not None and ROM <= value < ROM+size else None


def _starts(image, check):
    """Offsets of the functions that may load colours or tiles: near a palette, video memory or DMA address."""
    near = {4*m.start() for m in re.finditer(rb'\x05', image[3::4])
            if image[4*m.start()+2] == 0 and image[4*m.start()+1] < 4}
    near |= {m.start()*4 for m in re.finditer(rb'\x04', image[3::4])
             if image[4*m.start():4*m.start()+3] in (b'\xd4\0\0', b'\xd8\0\0', b'\xdc\0\0')}
    near |= {m.start()*4 for m in re.finditer(rb'\x06', image[3::4])
             if image[4*m.start()+2] < 2 and not image[4*m.start()]}
    check()
    near |= {m.start() for m in MADE.finditer(image) if m.start() % 2 == 0}
    pushes = [2*m.start() for m in re.finditer(rb'\xb5', image[1::2])]
    found = set()
    for at in sorted(near):
        found.update(pushes[bisect_left(pushes, at-REACH):bisect_left(pushes, at)])
        if len(found) >= MAX_FUNCTIONS:
            break
    return sorted(found)[:MAX_FUNCTIONS]


def _table(image, at):
    """The places a jump table just after offset `at` leads to: `mov pc, rN` has it behind the literals it uses."""
    at = at+3 & ~3
    for start in range(at, min(at+0x100, len(image)-4), 4):
        found = []
        for entry in range(start, min(start+4*MAX_TABLE, len(image)-3), 4):
            target = rom_offset(struct.unpack_from('<I', image, entry)[0] & ~1, len(image))
            if target is None or not at <= target < at+REACH*2:
                break
            found.append(target)
        if len(found) > 2:
            return found
    return []


def _call(image, target):
    """The BIOS call that the function at `target` only passes on, or None."""
    code = image[target:target+4] if 0 <= target < len(image) else b''
    return CALLS.get(code[0]) if len(code) == 4 and code[1] == 0xdf and code[2:] == b'\x70\x47' else None


def _follow(image, start, copied):
    """Report every copy that the function at `start` makes to copied(function, source, destination, size, how)."""
    size, visits, done, steps = len(image), {}, set(), 0
    todo = [(start, (None,)*16, (None, None))]

    def transfer(source, target, control):
        if None in (source, target, control) or not control >> 31 or control >> 23 & 3:
            return  # Not started, or a fill: its source stays on one value.
        copied(start, source, target, ((control & 0xffff) or 0x10000)*(4 if control >> 26 & 1 else 2), 'DMA')

    while todo and steps < MAX_STEPS:
        state = todo.pop()
        if state in done:
            continue
        done.add(state)
        at, known, channel = state
        regs, channel = list(known), list(channel)
        while visits.get(at, 0) < MAX_VISITS and 0 <= at < size-3 and steps < MAX_STEPS:
            visits[at] = visits.get(at, 0)+1
            steps += 1
            op = image[at] | image[at+1] << 8
            here, at = at, at+2
            top, d, s = op >> 11, op & 7, op >> 3 & 7
            if top == 0b01001:  # ldr rD, [pc, #n]
                literal = (here+4 & ~3)+(op & 0xff)*4
                regs[op >> 8 & 7] = struct.unpack_from('<I', image, literal)[0] if literal+4 <= size else None
            elif top == 0b00100:
                regs[op >> 8 & 7] = op & 0xff
            elif top in (0b00110, 0b00111):
                r, value = op >> 8 & 7, op & 0xff
                if regs[r] is not None:
                    regs[r] = regs[r]+(value if top == 0b00110 else -value) & 0xffffffff
            elif top in (0, 1):
                shift = op >> 6 & 31
                value = regs[s]
                regs[d] = (None if value is None else value << shift & 0xffffffff if top == 0
                           else value >> (shift or 32))
            elif top == 3:  # adds and subs of a register or a small number
                other = op >> 6 & 7
                value = other if op & 0x400 else regs[other]
                regs[d] = (None if None in (regs[s], value)
                           else regs[s]+(-value if op & 0x200 else value) & 0xffffffff)
            elif op >> 10 == 0b010000:
                what = op >> 6 & 15
                if what == 0b1100:
                    regs[d] = None if None in (regs[d], regs[s]) else regs[d] | regs[s]
                elif what not in (0b1000, 0b1010, 0b1011):  # tst, cmp and cmn change no register
                    regs[d] = None
            elif op >> 10 == 0b010001:
                high, low, what = op >> 3 & 15, op & 7 | op >> 4 & 8, op >> 8 & 3
                if what == 3:
                    break
                if low == 15 and what != 1:
                    todo += [(target, tuple(regs), tuple(channel)) for target in _table(image, at)]
                    break
                if what == 2:
                    regs[low] = regs[high]
                elif what == 0:
                    regs[low] = None
            elif top == 0b01100 or top == 0b10000:  # str and strh rD, [rS, #n]
                if regs[s] is not None:
                    wide = top == 0b01100
                    place = regs[s]+(op >> 6 & 31)*(4 if wide else 2)
                    value = regs[d]
                    if wide and place in (DMA, DMA+4):
                        channel[(place-DMA)//4] = value
                    elif wide and place == DMA+8:
                        transfer(*channel, value)
            elif top in (0b01101, 0b01111, 0b10001) or op >> 12 == 0b0101 and op >> 9 & 7 > 2:
                regs[d] = None
            elif top in (0b10010, 0b10011):
                if top == 0b10011:
                    regs[op >> 8 & 7] = None
            elif top in (0b10100, 0b10101):
                regs[op >> 8 & 7] = None
            elif top == 0b11000:  # stmia rB!, {...}: all three channel registers at once, or one by one
                base = op >> 8 & 7
                for r in range(8):
                    if op >> r & 1 and regs[base] is not None:
                        place = regs[base]
                        if place in (DMA, DMA+4):
                            channel[(place-DMA)//4] = regs[r]
                        elif place == DMA+8:
                            transfer(*channel, regs[r])
                        regs[base] = place+4
            elif top == 0b11001:
                for r in range(8):
                    if op >> r & 1:
                        regs[r] = None
                regs[op >> 8 & 7] = None
            elif op >> 9 == 0b1011110:
                if op & 0x100:
                    break
                for r in range(8):
                    if op >> r & 1:
                        regs[r] = None
            elif top == 0b11100:
                at = here+4+((op & 0x7ff) ^ 0x400)*2-0x800
            elif op >> 12 == 0b1101 and op >> 8 & 15 < 14:
                todo.append((here+4+((op & 0xff) ^ 0x80)*2-0x100, tuple(regs), tuple(channel)))
                state = (at, tuple(regs), tuple(channel))
                if state in done:
                    break
                done.add(state)
            elif top == 0b11110:
                low = image[at] | image[at+1] << 8
                if low >> 11 != 0b11111:
                    break
                target = here+4+((op & 0x7ff) ^ 0x400)*0x1000-0x400000+(low & 0x7ff)*2
                at += 2
                name = _call(image, target)
                source, to, control = regs[:3]
                if name in ('CpuSet', 'CpuFastSet'):
                    if None not in (source, to, control) and not control >> 24 & 1:
                        wide = 4 if name == 'CpuFastSet' or control >> 26 & 1 else 2
                        copied(start, source, to, (control & 0x1fffff)*wide, name)
                elif name:
                    if None not in (source, to):
                        copied(start, source, to, None, name)
                else:
                    for n in range(1, 4):
                        if regs[n] is not None and PALETTE <= regs[n] < PALETTE_END:
                            copied(start, regs[n-1], regs[n], None, 'call')
                regs[:4] = [None]*4
                regs[12] = None
            elif op >> 8 in (0xde, 0xdf) or top in (0b11101, 0b11111):
                break


def find(image, *, check=lambda: None):
    """[dict(function, source, target, size, how)] by source: offsets in `image`, `size` None when it isn't stated."""
    size, found = len(image), {}

    def copied(function, source, target, length, how):
        at = rom_offset(source, size)
        if at is None or length is not None and not 0 < length <= size-at:
            return
        if PALETTE <= target < PALETTE_END or VIDEO <= target < VIDEO_END:
            found.setdefault((at, target, length), dict(function=function, source=at, target=target, size=length,
                                                        how=how))

    for number, start in enumerate(_starts(image, check)):
        if number % 64 == 0:
            check()
        _follow(image, start, copied)
    return sorted(found.values(), key=lambda c: (c['source'], c['target'], c['size'] or 0))


def bank_choices(copies, bank, target=OBJ_PALETTE, *, near=None):
    """Offsets of the 16 colours the code puts in `bank`, the likeliest first.

    A game loads one set of colours for its menus and another to play, and may then replace a few banks for a stage.
    `near` is a (start, end) in the image: colours stored among the things they are for come first.
    """
    whole, part = [], []
    for copy in copies:
        at = target+bank*32-copy['target']
        if copy['target'] >= PALETTE_END or not 0 <= at or copy['target'] < target and target == OBJ_PALETTE \
                and copy['size'] != 0x400 or at+32 > (copy['size'] or 0x200):
            continue
        (whole if (copy['size'] or 0) >= 0x200 else part).append(copy['source']+at)
    if near:
        whole.sort(key=lambda at: (not near[0] <= at < near[1], at))
        part.sort(key=lambda at: (not near[0] <= at < near[1], at))
    return list(dict.fromkeys(whole+part))
