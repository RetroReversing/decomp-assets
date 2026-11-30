"""Trace bounded F3DEX graphics tasks to their captured texture loads."""

import struct

from . import display_lists

_WORD = struct.Struct('>I')
_COMMAND = struct.Struct('>II')
_MAX_COMMANDS = 200000
_MAX_DEPTH = 18


def _task_info(ram, at):
    if at % 8 or at+64 > len(ram) or _WORD.unpack_from(ram, at)[0] != 1:
        return None
    boot, code, data, size, display = (_WORD.unpack_from(ram, at+i)[0] for i in (8, 16, 24, 28, 48))
    if not all(0x80000000 <= p < 0x80000000+len(ram) for p in (boot, code, data, display)):
        return None
    data &= 0x1fffffff
    if not 0 < size <= 0x800 or data+size > len(ram) or display % 8:
        return None
    ucode = ram[data:data+size]
    marker = ucode.find(b'RSP Gfx ucode ')
    if marker < 0:
        return None
    name = ucode[marker:marker+128].split(b'\0', 1)[0]
    if b'F3DEX' in name and b' 2.' in name:
        return display & 0x1fffffff, 2
    if (b'F3DEX' in name or b'F3DLX' in name) and b' 1.' in name:
        return display & 0x1fffffff, 1
    return None


def _task(ram, at):
    """The F3DEX2 task interface also used by runtime model tracing."""
    task = _task_info(ram, at)
    return task[0] if task is not None and task[1] == 2 else None


def _trace(ram, start, check):
    """Flatten calls with the segment state at each texture-image command."""
    segments = [None]*16
    stack = []
    commands = bytearray()
    pc = start
    for step in range(_MAX_COMMANDS):
        if not step % 256:
            check()
        if pc % 8 or not 0x400 <= pc <= len(ram)-8:
            return None
        word, value = _COMMAND.unpack_from(ram, pc)
        pc += 8
        opcode = word >> 24
        if word >> 16 == 0xdb06:
            index = (word & 0xffff)//4
            if index >= 16 or word & 3:
                return None
            segments[index] = value & 0x1fffffff
        elif opcode in (0x01, 0xde, 0xfd):
            if 0x80000000 <= value < 0xc0000000:
                address = value & 0x1fffffff
            else:
                segment = value >> 24
                if segment >= 16 or segments[segment] is None:
                    if opcode == 0xde:
                        return None
                    commands.extend(_COMMAND.pack(word, 0xff000000))
                    continue
                address = segments[segment]+(value & 0xffffff)
            if address >= len(ram):
                return None
            if opcode in (0x01, 0xfd):
                value = 0x80000000 | address
            else:
                commands.extend(_COMMAND.pack(word, value))
                if not (word >> 16) & 1:
                    if len(stack) >= _MAX_DEPTH:
                        return None
                    stack.append(pc)
                pc = address
                continue
        commands.extend(_COMMAND.pack(word, value))
        if opcode == 0xdf:
            if stack:
                pc = stack.pop()
            else:
                return bytes(commands)
    return None


def _trace_f3dex1(ram, start, check, *, resolve_vertices=False):
    """Flatten F3DEX/F3DLX 1.x calls and resolve texture segment addresses."""
    segments = [None] * 16
    stack = []
    commands = bytearray()
    pc = start
    for step in range(_MAX_COMMANDS):
        if not step % 256:
            check()
        if pc % 8 or not 0x400 <= pc <= len(ram)-8:
            return None
        word, value = _COMMAND.unpack_from(ram, pc)
        pc += 8
        opcode = word >> 24
        if opcode == 0xbc and word & 0xff == 6:
            offset = (word >> 8) & 0xffff
            if offset % 4 or offset // 4 >= 16:
                return None
            segments[offset // 4] = value & 0x1fffffff
        elif opcode in ((0x04, 0x06, 0xfd) if resolve_vertices else (0x06, 0xfd)):
            if opcode == 0x06 and (word & 0xffff or (word >> 16) & 0xff not in (0, 1)):
                return None
            if 0x80000000 <= value < 0xc0000000:
                address = value & 0x1fffffff
            else:
                segment = value >> 24
                if segment >= 16 or segments[segment] is None:
                    if opcode == 0x06:
                        return None
                    commands.extend(_COMMAND.pack(word, 0xff000000))
                    continue
                address = segments[segment] + (value & 0xffffff)
            if address >= len(ram):
                return None
            if opcode == 0x06:
                if not (word >> 16) & 1:
                    if len(stack) >= _MAX_DEPTH:
                        return None
                    stack.append(pc)
                pc = address
                continue
            value = 0x80000000 | address
        elif opcode == 0xb8:
            if word != 0xb8000000 or value:
                return None
            if stack:
                pc = stack.pop()
                continue
            commands.extend(_COMMAND.pack(word, value))
            return bytes(commands)
        commands.extend(_COMMAND.pack(word, value))
    return None


def observations(snapshots, *, check=lambda: None):
    """Yield texture commands from complete captured tasks, with physical RAM pointers."""
    result = []
    for ram in snapshots:
        at = 0
        while (at := ram.find(b'\0\0\0\1', at)) >= 0:
            check()
            task = at
            at += 4
            info = _task_info(ram, task)
            if info is None:
                continue
            start, version = info
            commands = (_trace(ram, start, check) if version == 2 else _trace_f3dex1(ram, start, check))
            if not commands:
                continue
            for item in display_lists._textures(commands, dict(start=0, end=len(commands)-8)):
                address, size = item['address'], item['bytes']
                if item['space'] != 128 or not 0 <= address <= len(ram)-size:
                    continue
                palette = None
                if 'palette_address' in item:
                    p, n = item['palette_address'], item['palette_entries']*2
                    if item['palette_space'] != 128 or not 0 <= p <= len(ram)-n:
                        continue
                    palette = bytes(ram[p:p+n])
                result.append((bytes(ram[address:address+size]), palette, item))
    return result
