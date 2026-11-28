"""Bounded MSB-first LZW streams with a decoded-size header."""

_LIMIT = 8 * 1024 * 1024


def decode(source):
    """Return the decoded bytes and consumed length, or None for an invalid stream."""
    if len(source) < 6:
        return None
    expected = int.from_bytes(source[:4], 'big')
    if not 0 < expected <= _LIMIT:
        return None
    data = memoryview(source)[4:]
    table = [bytes((i,)) for i in range(256)] + [None, None]
    output = bytearray()
    width, bit, previous = 9, 0, None
    while bit + width <= len(data) * 8:
        at, shift = divmod(bit, 8)
        chunk = int.from_bytes(data[at:at+3], 'big') << (8 * max(0, 3-len(data[at:at+3])))
        code = chunk >> (24-width-shift) & ((1 << width)-1)
        bit += width
        if code == 256:
            table = table[:258]
            width, previous = 9, None
            continue
        if code == 257:
            return (bytes(output), 4+(bit+7)//8) if len(output) == expected else None
        if code < len(table):
            value = table[code]
        elif code == len(table) and previous is not None:
            value = previous+previous[:1]
        else:
            return None
        if value is None or len(output)+len(value) > expected:
            return None
        output.extend(value)
        if previous is not None and len(table) < 4096:
            table.append(previous+value[:1])
            # This stream grows one code before a power of two.
            if width < 12 and len(table) == (1 << width)-1:
                width += 1
        previous = value
    return None
