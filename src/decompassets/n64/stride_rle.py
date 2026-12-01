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
