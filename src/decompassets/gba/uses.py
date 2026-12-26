"""What the code does with bytes nothing else describes: a value read from the cartridge, followed to where it is put.

Screen maps, colours and small tables have nothing in them to be found by, but the code that reads them says what they
are. This follows Thumb functions that name bytes no other recogniser knows, into the functions they call, keeping for
each value which address of the cartridge it was read through. A halfword that ends up in video memory with a number
added to it is an entry of a screen map; one put in palette memory is a colour; one put in sprite memory describes a
sprite; and what is only read is a table of values of that width.

A pointer that the start-up code gives its value (startup.py) is read as that value. The code rarely says how long a
table is: each is taken to end where the next thing begins, so all of these are `tentative`.
"""
from __future__ import annotations

import re
import struct
from bisect import bisect_left, bisect_right

from . import canvas, loads, pictures, screen_maps

ROM = loads.ROM
MAP, SPRITES, TABLE = 'gba-drawn-map', 'gba-sprite-values', 'gba-read-table'
PALETTE, VIDEO, OBJECTS = 'palette', 'video', 'sprites'
AREAS = ((loads.PALETTE, loads.PALETTE_END, PALETTE), (loads.VIDEO, loads.VIDEO_END, VIDEO),
         (0x07000000, 0x07000400, OBJECTS))
LONGEST = 0x2000  # bytes of one table: the largest text background
SHORTEST = 4
MAX_DEPTH = 4  # calls followed below the function that names the bytes
MAX_VISITS = 2  # of one instruction in one call: the first turn of a loop tells what it does
MAX_CALL_STEPS, MAX_STEPS = 3000, 400_000
STARTS = 3  # functions tried for a literal, the nearest first
REACH = 0x1000
HEADER = 0xc0  # bytes of the cartridge header
SLOTS = 8  # words of arguments on the stack that tell one call from another
TEXT = re.compile(rb'[\t\n\r\x20-\x7e\0]*\Z|[\t\n\r\x20-\x7e]{4,}\0')


class Near:
    """The address `base`, as the code names it, plus `off`: None when that is only known at run time."""
    __slots__ = ('base', 'off')

    def __init__(self, base, off=0):
        self.base, self.off = base, off

    def key(self):
        return 'near', self.base, self.off


class Read:
    """A value read through the address `base` of the cartridge, `changed` once a number was added to it."""
    __slots__ = ('base', 'changed')

    def __init__(self, base, changed=False):
        self.base, self.changed = base, changed

    def key(self):
        return 'read', self.base, self.changed


def _key(value):
    return value.key() if isinstance(value, (Near, Read)) else value


def _number(value):
    if isinstance(value, Near):
        return None if value.off is None else value.base+value.off & 0xffffffff
    return None if isinstance(value, Read) else value


def _area(address):
    return next((name for low, high, name in AREAS if low <= address < high), None)


class _Follower:
    def __init__(self, image, memory, wanted):
        self.image, self.size, self.memory, self.wanted = image, len(image), memory, wanted
        self.steps, self.done = 0, {}  # {a call: how deep it was}
        self.reads, self.puts = {}, {}  # address: {widths}, {(area, width, changed)}
        self.readers, self.literals = {}, set()
        self.tables = {}
        self.code = []  # (start, end) of what the functions reach, their literals and jump tables too

    def cases(self, at):
        """Where the jump table after the code at `at` leads."""
        if at not in self.tables:
            self.tables[at] = list(dict.fromkeys(loads._table(self.image, at)))
        return self.tables[at]

    def _names(self, address):
        """Whether an address is one whose bytes the image holds, or one that says what is put there."""
        return (ROM <= address < ROM+self.size or _area(address) is not None
                or self.memory.offset(address) is not None)

    def _pointer(self, value):
        if isinstance(value, int) and self._names(value):
            return Near(value)
        return value if isinstance(value, Near) else None

    def _home(self, address):
        """Where in the image the bytes of an address are, or None."""
        return address-ROM if ROM <= address < ROM+self.size else self.memory.offset(address)

    def _tells(self, value):
        """Whether a value given to a function is one that this looks for the use of."""
        if isinstance(value, Read):
            return value.base in self.wanted
        pointer = self._pointer(value)
        return pointer is not None and self._home(pointer.base) in self.wanted

    def add(self, a, b, sign=1):
        pointer = self._pointer(a)
        other = b
        if pointer is None and sign > 0:
            pointer, other = self._pointer(b), a
        if pointer is not None and self._pointer(other) is None:
            other = _number(other)
            return Near(pointer.base, None if None in (pointer.off, other) else pointer.off+sign*other)
        for value, other in ((a, b), (b, a)):
            if isinstance(value, Read):
                return Read(value.base, value.changed or other != 0)
        a, b = _number(a), _number(b)
        return None if None in (a, b) else a+sign*b & 0xffffffff

    def mixed(self, a, b, work):
        """The result of an operation other than adding."""
        for value in (a, b):
            if isinstance(value, Read):
                return Read(value.base, value.changed)
        a, b = _number(a), _number(b)
        return None if None in (a, b) else work(a, b) & 0xffffffff

    def load(self, address, width, function):
        pointer = self._pointer(address)
        if pointer is None:
            return None
        home = self._home(pointer.base)
        if home is None:
            return None
        if width == 4 and pointer.off is not None and 0 <= home+pointer.off <= self.size-4:
            value = struct.unpack_from('<I', self.image, home+pointer.off)[0]
            if self._names(value):
                return Near(value)
        if pointer.base < ROM:
            return None  # a variable has its starting value only until the game changes it
        self.reads.setdefault(home, set()).add(width)
        self.readers.setdefault(home, function)
        return Read(home)

    def store(self, address, value, width):
        pointer = self._pointer(address)
        if isinstance(value, Read) and pointer is not None and (area := _area(pointer.base)):
            self.puts.setdefault(value.base, set()).add((area, width, value.changed))

    def run(self, start, regs=(None,)*4, passed=(), depth=0):
        """Follow the function at `start`, called with these registers and words on the stack."""
        key = start, tuple(map(_key, regs)), tuple(map(_key, passed))
        if self.done.get(key, MAX_DEPTH+1) <= depth:
            return
        self.done[key] = depth
        reached = start
        image, size, visits, steps = self.image, self.size, {}, 0
        stack = {4*n: value for n, value in enumerate(passed) if value is not None}
        todo = [(start, list(regs)+[None]*12, 0, stack)]
        while todo and steps < MAX_CALL_STEPS:
            at, regs, sp, stack = todo.pop()
            while 0 <= at < size-3 and visits.get(at, 0) < MAX_VISITS and steps < MAX_CALL_STEPS:
                if self.steps >= MAX_STEPS:
                    return
                visits[at] = visits.get(at, 0)+1
                steps += 1
                self.steps += 1
                op = image[at] | image[at+1] << 8
                here, at = at, at+2
                top, d, s, five = op >> 11, op & 7, op >> 3 & 7, op >> 6 & 31
                if top == 0b01001:  # ldr rD, [pc, #n]
                    literal = (here+4 & ~3)+(op & 0xff)*4
                    reached = max(reached, literal+4)
                    if not depth:
                        self.literals.add(literal)
                    regs[op >> 8 & 7] = struct.unpack_from('<I', image, literal)[0] if literal+4 <= size else None
                elif top == 0b00100:
                    regs[op >> 8 & 7] = op & 0xff
                elif top in (0b00110, 0b00111):
                    r = op >> 8 & 7
                    regs[r] = self.add(regs[r], op & 0xff, 1 if top == 0b00110 else -1)
                elif top < 3:
                    if top == 0:
                        regs[d] = regs[s] if not five else self.mixed(regs[s], five, lambda a, b: a << b)
                    else:
                        regs[d] = self.mixed(regs[s], five or 32, lambda a, b: a >> b)
                elif top == 3:
                    other = op >> 6 & 7
                    value = other if op & 0x400 else regs[other]
                    regs[d] = (regs[s] if op & 0x400 and not other
                               else self.add(regs[s], value, -1 if op & 0x200 else 1))
                elif op >> 10 == 0b010000:
                    what = op >> 6 & 15
                    if what in (0b1000, 0b1010, 0b1011):  # tst, cmp and cmn change no register
                        pass
                    elif what == 0b1100:
                        regs[d] = self.mixed(regs[d], regs[s], lambda a, b: a | b)
                    elif what == 0b1101:
                        regs[d] = self.mixed(regs[d], regs[s], lambda a, b: a*b)
                    elif what == 0:
                        regs[d] = self.mixed(regs[d], regs[s], lambda a, b: a & b)
                    elif what in (0b1001, 0b1111):
                        regs[d] = None
                    else:
                        regs[d] = self.mixed(regs[d], regs[s], lambda a, b: a) if isinstance(regs[d], Read) else None
                elif op >> 10 == 0b010001:
                    high, low, what = op >> 3 & 15, op & 7 | op >> 4 & 8, op >> 8 & 3
                    if what == 3:
                        break
                    if low == 15 and what != 1:
                        cases = self.cases(at)
                        reached = max([reached, *cases])
                        todo += [(target, list(regs), sp, dict(stack)) for target in cases]
                        break
                    if low == 13 and what != 1:
                        break  # a frame of a size only known at run time
                    if what == 2:
                        regs[low] = regs[high] if high != 13 else None
                    elif what == 0:
                        regs[low] = self.add(regs[low], regs[high]) if high != 13 else None
                elif top in (0b01100, 0b01110, 0b10000):  # str, strb and strh rD, [rS, #n]
                    width = {0b01100: 4, 0b01110: 1, 0b10000: 2}[top]
                    self.store(regs[s], regs[d], width)
                elif top in (0b01101, 0b01111, 0b10001):
                    width = {0b01101: 4, 0b01111: 1, 0b10001: 2}[top]
                    regs[d] = self.load(self.add(regs[s], five*width) if five else regs[s], width, start)
                elif op >> 12 == 0b0101:  # by register: str strh strb ldrsb ldr ldrh ldrb ldrsh
                    what = op >> 9 & 7
                    address = self.add(regs[s], regs[op >> 6 & 7])
                    if what < 3:
                        self.store(address, regs[d], (4, 2, 1)[what])
                    else:
                        regs[d] = self.load(address, (1, 4, 2, 1, 2)[what-3], start)
                elif top == 0b10010:
                    stack[sp+(op & 0xff)*4] = regs[op >> 8 & 7]
                elif top == 0b10011:
                    regs[op >> 8 & 7] = stack.get(sp+(op & 0xff)*4)
                elif top in (0b10100, 0b10101):
                    regs[op >> 8 & 7] = None
                elif op >> 8 == 0b10110000:
                    sp += (op & 0x7f)*(-4 if op & 0x80 else 4)
                elif op >> 9 == 0b1011010:  # push
                    pushed = [regs[r] for r in range(8) if op >> r & 1]+[None]*(op >> 8 & 1)
                    sp -= 4*len(pushed)
                    stack.update({sp+4*n: value for n, value in enumerate(pushed)})
                elif op >> 9 == 0b1011110:
                    if op & 0x100:
                        break
                    for r in range(8):
                        if op >> r & 1:
                            regs[r] = stack.get(sp)
                            sp += 4
                elif top == 0b11000:
                    base = op >> 8 & 7
                    for r in range(8):
                        if op >> r & 1:
                            self.store(regs[base], regs[r], 4)
                            regs[base] = self.add(regs[base], 4)
                elif top == 0b11001:
                    base, wide = op >> 8 & 7, op & 0xff
                    address = regs[base]
                    for r in range(8):
                        if wide >> r & 1:
                            regs[r] = self.load(address, 4, start)
                            address = self.add(address, 4)
                    if not wide >> base & 1:
                        regs[base] = address
                elif top == 0b11100:
                    at = here+4+((op & 0x7ff) ^ 0x400)*2-0x800
                elif op >> 12 == 0b1101 and op >> 8 & 15 < 14:
                    todo.append((here+4+((op & 0xff) ^ 0x80)*2-0x100, list(regs), sp, dict(stack)))
                elif top == 0b11110:
                    low = image[at] | image[at+1] << 8
                    if low >> 11 != 0b11111:
                        break
                    target = here+4+((op & 0x7ff) ^ 0x400)*0x1000-0x400000+(low & 0x7ff)*2
                    at += 2
                    given = regs[:4]
                    words = [stack.get(sp+4*n) for n in range(SLOTS)]
                    if 0 <= target < size and any(map(self._tells, given+words)):
                        self.run(target, given, words, depth+1)
                    regs[:4] = [None]*4
                    regs[12] = None
                elif op >> 8 in (0xde, 0xdf) or top in (0b11101, 0b11111):
                    break
            reached = max(reached, at)
        self.code.append((start, reached))


def pointed(image, memory):
    """{offset in the image: places of the words that name it}, directly or where the start-up code copies it."""
    found, size = {}, len(image)
    for match in re.finditer(rb'[\x02\x03\x08\x09]', image[3::4]):
        at = 4*match.start()
        value = struct.unpack_from('<I', image, at)[0]
        home = value-ROM if value >= ROM else memory.offset(value) if memory.copies else None
        if home is not None and home < size:
            found.setdefault(home, []).append(at)
    return found


def _called(image):
    """Offsets of the functions that Thumb code calls."""
    found = set()
    for match in re.finditer(rb'(?=[\s\S][\xf0-\xf7][\s\S][\xf8-\xff])', image):
        at = match.start()
        if at % 2 == 0:
            high, low = struct.unpack_from('<2H', image, at)
            found.add(at+4+((high & 0x7ff) ^ 0x400)*0x1000-0x400000+(low & 0x7ff)*2)
    return found


def _merged(spans):
    known = []
    for start, end in sorted(spans):
        if known and start <= known[-1][1]:
            known[-1][1] = max(end, known[-1][1])
        else:
            known.append([start, end])
    return known


def find(image, taken, memory, *, check=lambda: None):
    """[dict(offset, size, function, widths, puts)] of the bytes outside `taken` whose use the code shows."""
    known = _merged(taken)
    starts = [start for start, _ in known]

    def free(at):
        before = bisect_right(starts, at)
        return not before or known[before-1][1] <= at

    named = pointed(image, memory)
    wanted = {at: words for at, words in named.items() if at >= HEADER and free(at)}
    pushes = [2*m.start() for m in re.finditer(rb'\xb5', image[1::2])]
    follower = _Follower(image, memory, wanted)
    for number, word in enumerate(sorted({word for words in wanted.values() for word in words})):
        if number % 64 == 0:
            check()
        at = bisect_left(pushes, word)
        for start in reversed(pushes[max(0, at-STARTS):at]):
            if word in follower.literals or word-start > REACH:
                break
            follower.run(start)
        if follower.steps >= MAX_STEPS:
            break
    code = _merged(follower.code)
    begins = [start for start, _ in code]

    def in_code(at):
        before = bisect_right(begins, at)
        return before and at < code[before-1][1]

    used = {at for at in follower.reads if at in wanted and not in_code(at)}
    if not used:
        return []
    ends = sorted(set(named) | _called(image) | set(starts) | {len(image)})
    found = []
    for at in sorted(used):
        end = ends[bisect_right(ends, at)]
        if SHORTEST <= end-at <= LONGEST and image[at:end].strip(image[at:at+1]):  # one value over and over is fill
            found.append(dict(offset=at, size=end-at, function=follower.readers[at], widths=follower.reads[at],
                              puts=follower.puts.get(at, set())))
    return found


def _code(data):
    """Whether the bytes are more likely instructions, which games copy to RAM a word at a time, than a table."""
    always = sum(top >> 4 == 0xe for top in data[3::4])  # ARM: most instructions run whatever the flags
    return len(data) >= 2 and data[1] == 0xb5 and data[0] < 0x80 or len(data) >= 16 and always >= len(data)//4*0.6


def regions(image, taken, memory, *, check=lambda: None):
    """The maps, colours and tables that the code uses, outside `taken`: (start, end) of what is already known."""
    found = find(image, taken, memory, check=check)
    before = None
    for use in found:
        areas = {area for area, _, _ in use['puts']}
        use['what'] = (PALETTE if PALETTE in areas and use['widths'] == {2} and use['size'] >= 32 else
                       MAP if (VIDEO, 2, True) in use['puts'] and use['widths'] == {2} else
                       SPRITES if OBJECTS in areas else VIDEO if VIDEO in areas else TABLE)
        if use['what'] == MAP:
            # The code may draw only the lower rows of a map. After another map there is no telling.
            floor = max((end for _, end in taken if end <= use['offset']), default=HEADER)
            if before and before['offset'] >= floor:
                floor = use['offset'] if before['what'] == MAP else before['offset']+SHORTEST
            use['begins'] = screen_maps.begins(image, use['offset'], floor)
        before = use
    begins = sorted(use['begins'] for use in found if 'begins' in use)
    result = []
    for use in found:
        start, end = use['offset'], use['offset']+use['size']
        after = bisect_right(begins, start)
        if after < len(begins) and use['what'] != MAP:
            end = min(end, begins[after])
        end -= (end-start) % (32 if use['what'] == PALETTE else min(use['widths']))
        entry = _region(image, start, end, use)
        if entry:
            result.append(entry)
    return result


def _region(image, start, end, use):
    what, size, code = use['what'], end-start, f"The code at {use['function']:#x}"
    ends = 'It is taken to end where the next thing begins.'
    base = dict(offset=start, size=size, kind='data', confidence='tentative')
    if use['widths'] == {1} and TEXT.match(image[start:end]):
        return None  # text says what it is, and drawing it puts it in video memory
    if what == PALETTE:
        return dict(base, kind='palette', layout=pictures.PALETTE, frames=1, palettes=1,
                    label=f'Palette ({size//2} colours)', reason=f'{code} puts these colours in palette memory. {ends}',
                    preview_settings=canvas.shown(start, width=128, height=size//32*8,
                                                  display_format='BGR555 palette'))
    if what == MAP:
        start, size = use['begins'], end-use['begins']
        more = (f' The first {use["offset"]-start:,} bytes read like the rest of it, but nothing names them.'
                if start < use['offset'] else '')
        return dict(base, offset=start, size=size, layout=MAP, label=f'Screen map ({size//2:,} entries)',
                    reason=f'{code} reads tile numbers here, and the sums go to video memory. {ends}{more}')
    if what == SPRITES:
        return dict(base, layout=SPRITES, label=f'Sprite table ({size:,} bytes)',
                    reason=f'{code} puts values from here in sprite memory. {ends}')
    if what == VIDEO:
        return dict(base, layout=TABLE, label=f'Copied to video memory ({size:,} bytes)',
                    reason=f'{code} puts these values in video memory as they are. {ends}')
    if use['widths'] == {4} and _code(image[start:end]):
        return None
    sizes = [str(8*width) for width in sorted(use['widths'])]
    what = (f'Table of {sizes[0]}-bit values' if len(sizes) == 1
            else f'Records of {", ".join(sizes[:-1])} and {sizes[-1]}-bit values')
    return dict(base, size=size, layout=TABLE, label=f'{what} ({size:,} bytes)',
                reason=f'{code} reads values of that size here. {ends}')

