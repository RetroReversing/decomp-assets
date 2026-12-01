"""Bounded decoder for terminated byte streams with row-stride back-references."""

_LIMIT = 4 * 1024 * 1024
_MULTIPLIERS = (1, 1, 1, 1, 1, 2, 2, 2)
_OFFSETS = (-2, -1, 0, 1, 2, -1, 0, 1)


def decode(source, *, limit=_LIMIT):
    """Return (decoded bytes, consumed bytes), or None for an incomplete stream."""
    if not 0 < limit <= _LIMIT:
        return None
    out = bytearray()
    position, stride = 0, 4
    while position < len(source):
        command = source[position]
        position += 1
        if command == 0xff:
            return (bytes(out), position) if out else None
        if command < 0x80:
            count = (command & 15)+1
            back = stride*_MULTIPLIERS[command >> 4]+_OFFSETS[command >> 4]
            if not 0 < back <= len(out) or len(out)+count > limit:
                return None
            for _ in range(count):
                out.append(out[-back])
        elif command == 0x80:
            if position+2 > len(source):
                return None
            stride = int.from_bytes(source[position:position+2], 'big')
            position += 2
        elif command < 0xa0:
            if position >= len(source):
                return None
            count, back = (command & 31)+1, source[position]
            position += 1
            if not 0 < back <= len(out) or len(out)+count > limit:
                return None
            for _ in range(count):
                out.append(out[-back])
        elif command < 0xc0:
            count = (command & 31)+1
            if position+count > len(source) or len(out)+count > limit:
                return None
            out.extend(source[position:position+count])
            position += count
        elif command < 0xd0:
            count = (command & 15)+2
            if position >= len(source) or len(out)+count > limit:
                return None
            out.extend(bytes([source[position]])*count)
            position += 1
        elif command < 0xe0:
            count = (command & 15)+1
            if len(out)+count > limit:
                return None
            out.extend(bytes(count))
        else:
            count = (command & 15)+1
            if command < 0xf0:
                count *= 16
            if not out or len(out)+count > limit:
                return None
            out.extend(bytes([out[-1]])*count)
    return None


def _address(high, low):
    return ((high & 0xffff) << 16) + (low if low < 0x8000 else low-0x10000)


def _loader_directories(image, context, check):
    """Locate a paired-address loader and its ROM base through mapped code."""
    import struct

    segments = context.get('segments', ())
    found = set()
    for fn in context.get('functions', ()):
        check()
        start, size = fn.get('rom_offset'), fn.get('size', 0)
        if not isinstance(start, int) or not 32 <= size <= 0x10000 or start < 0 or start+size > len(image):
            continue
        code = image[start:start+size]
        words = struct.unpack(f'>{len(code)//4}I', code[:len(code)//4*4])
        # Indexed pairs, their shared base, and the next entry's end all feed
        # the same transfer. A header-like byte string alone is not evidence.
        if not all(word in words for word in (0x000278c0, 0x00ef1821, 0x8c680004, 0x8cf90000, 0x8c6c0008)):
            continue
        if sum(word >> 26 == 3 for word in words) < 2:
            continue
        tables = set()
        for high, low in zip(words, words[1:]):
            if high >> 16 != 0x3c07 or low >> 16 != 0x24e7:
                continue
            address = _address(high, low & 0xffff)
            mapped = {s['rom_start']+address-s['vram'] for s in segments
                      if s['vram'] <= address and address+16 <= s['vram']+s['rom_end']-s['rom_start']}
            if len(mapped) == 1:
                tables.update(mapped)
        highs = [word for word in words if word >> 16 == 0x3c0b]
        lows = [word for word in words if word >> 16 == 0x256b]
        bases = {_address(high, low & 0xffff) for high in highs for low in lows}
        found.update((table, base) for table in tables for base in bases if 0 <= base < len(image))
    return found


def resources(image, *, context=None, check=lambda: None):
    """Return bounded decoded members when code and a multi-entry directory agree."""
    candidates = []
    for table, base in sorted(_loader_directories(image, context or {}, check)):
        if table < 0 or table+20 > len(image):
            continue
        first = int.from_bytes(image[table:table+4], 'big')
        if first & 0xff000000 != 0x04000000:
            continue
        entries = []
        for offset in range(table, min(table+4096, len(image)-3), 4):
            value = int.from_bytes(image[offset:offset+4], 'big')
            if value >> 24 != first >> 24 or not 0 <= value-first <= len(image)-base:
                break
            entries.append(value-first)
        if len(entries) < 5:
            continue
        pairs = {(a, b) for a, b in zip(entries, entries[1:]) if a < b and b-a <= _LIMIT}
        found, total, compressed = [], 0, 0
        for lo, hi in sorted(pairs):
            check()
            if base+hi > len(image):
                continue
            compressed += hi-lo
            if compressed > 64*1024*1024:
                found = []
                break
            result = decode(image[base+lo:base+hi])
            if result is None:
                continue
            raw, used = result
            padding = image[base+lo+used:base+hi]
            if len(padding) > 15 or any(padding):
                continue
            total += len(raw)
            if total > 64*1024*1024:
                found = []
                break
            found.append((base+lo, hi-lo, raw))
        if len(found) >= 4:
            candidates.append(found)
    # Competing loader interpretations must not be silently selected.
    return candidates[0] if len(candidates) == 1 else []
