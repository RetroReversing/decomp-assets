"""`LZW.` streams: the magic, the unpacked size, then codes read least significant bit first.

Codes start at 9 bits and grow to 12; 0x100 clears the table and 0x101 ends the stream. A stream is accepted only
when every code is in the table and it unpacks to exactly the size its header states, so a magic found by chance
(a constant in the decompressor's own code) is refused.
"""
import re
import struct

MAGIC = b'LZW.'
LAYOUT = 'gba-lzw'
CLEAR, END = 0x100, 0x101
MAX_SIZE = 4 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_STREAMS = 8192


def decode(image, start, *, limit=MAX_SIZE):
    """(unpacked bytes, end offset of the stream) for the stream at `start`, or None."""
    if image[start:start+4] != MAGIC or start+10 > len(image):
        return None
    size = struct.unpack_from('<I', image, start+4)[0]
    if not 0 < size <= limit:
        return None
    base, bit, width, previous = start+8, 0, 9, None
    table: dict[int, bytes] = {}
    out = bytearray()
    while True:
        at = base+(bit >> 3)
        if base*8+bit+width > len(image)*8:
            return None
        code = (int.from_bytes(image[at:at+3], 'little') >> (bit & 7)) & ((1 << width)-1)
        bit += width
        if code == END:
            break
        if code == CLEAR:
            table.clear()
            width, previous = 9, None
            continue
        next_code = END+1+len(table)
        if previous is None:
            if code > 0xff:
                return None
            entry = bytes((code,))
        else:
            if code < CLEAR:
                entry = bytes((code,))
            elif code in table:
                entry = table[code]
            elif code == next_code:
                entry = previous+previous[:1]
            else:
                return None
            if next_code < 4096:
                table[next_code] = previous+entry[:1]
                if next_code+1 >= 1 << width and width < 12:
                    width += 1
        out += entry
        previous = entry
        if len(out) > size:
            return None
    if len(out) != size:
        return None
    return bytes(out), base+((bit+7) >> 3)


def find(image, *, check=lambda: None):
    """{start: (unpacked bytes, end)} for every whole stream on a word boundary."""
    found, total = {}, 0
    for match in re.finditer(re.escape(MAGIC), image):
        start = match.start()
        if start % 4:
            continue
        check()
        stream = decode(image, start, limit=min(MAX_SIZE, MAX_TOTAL-total))
        if not stream:
            continue
        found[start] = stream
        total += len(stream[0])
        if len(found) >= MAX_STREAMS:
            break
    return found


def region(start, stream):
    data, end = stream
    return dict(offset=start, size=end-start, kind='compressed', layout=LAYOUT, label='LZW stream',
                confidence='validated', expanded_size=len(data),
                reason=f'It decodes to exactly the {len(data):,} bytes its header states and ends on its end code.')
