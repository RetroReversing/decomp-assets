"""LZHUF streams: Haruyasu Yoshizaki's LZSS with an adaptive Huffman tree (lzhuf.c, 1988; N=4096, F=60, THRESHOLD=2).

An N64 puzzle game keeps ~210 resources (8 MB expanded) as LZHUF streams behind a table of offsets, each after a
big-endian 32-bit expanded size; its decoder starts with the window zeroed, where lzhuf.c fills it with spaces, so
`fill` chooses. Nothing in a stream identifies it, so a caller accepts one only when the decoder consumes about the
bytes the stream was given.
"""

from .formats import MAX_BYTES, AssetError

N, F, THRESHOLD = 4096, 60, 2
N_CHAR = 256 - THRESHOLD + F
T = N_CHAR * 2 - 1
R = T - 1
MAX_FREQ = 0x8000
# The upper six bits of a match position: its code (canonical, at most 8 bits) and that code's length.
P_LEN = [3] + [4] * 3 + [5] * 8 + [6] * 12 + [7] * 24 + [8] * 16
P_CODE = []
for _length, _count, _first in ((3, 1, 0x00), (4, 3, 0x20), (5, 8, 0x50), (6, 12, 0x90), (7, 24, 0xc0), (8, 16, 0xf0)):
    P_CODE += [_first + (i << (8 - _length)) for i in range(_count)]
D_CODE, D_LEN = [0] * 256, [0] * 256
for _upper, (_code, _length) in enumerate(zip(P_CODE, P_LEN)):
    for _k in range(1 << (8 - _length)):
        D_CODE[_code + _k], D_LEN[_code + _k] = _upper, _length


class Tree:
    """The adaptive Huffman tree both ends keep in step: leaves T.. are the N_CHAR symbols, R is the root."""

    def __init__(self):
        self.freq = [1] * N_CHAR + [0] * (T - N_CHAR + 1)
        self.son, self.prnt = [0] * T, [0] * (T + N_CHAR)
        for i in range(N_CHAR):
            self.son[i], self.prnt[i + T] = i + T, i
        i = 0
        for j in range(N_CHAR, T):
            self.freq[j] = self.freq[i] + self.freq[i + 1]
            self.son[j] = i
            self.prnt[i] = self.prnt[i + 1] = j
            i += 2
        self.freq[T] = 0xffff
        self.prnt[R] = 0

    def _rebuild(self):
        freq, son, prnt = self.freq, self.son, self.prnt
        j = 0
        for i in range(T):
            if son[i] >= T:
                freq[j], son[j] = (freq[i] + 1) // 2, son[i]
                j += 1
        i = 0
        for j in range(N_CHAR, T):
            f = freq[i] + freq[i + 1]
            k = j - 1
            while f < freq[k]:
                k -= 1
            k += 1
            freq[k + 1:j + 1], son[k + 1:j + 1] = freq[k:j], son[k:j]
            freq[k], son[k] = f, i
            i += 2
        for i in range(T):
            k = son[i]
            prnt[k] = i
            if k < T:
                prnt[k + 1] = i

    def update(self, symbol):
        freq, son, prnt = self.freq, self.son, self.prnt
        if freq[R] == MAX_FREQ:
            self._rebuild()
        c = prnt[symbol + T]
        while True:
            freq[c] += 1
            k, n = freq[c], c + 1
            if k > freq[n]:
                while k > freq[n + 1]:
                    n += 1
                freq[c], freq[n] = freq[n], k
                i = son[c]
                prnt[i] = n
                if i < T:
                    prnt[i + 1] = n
                j = son[n]
                son[n] = i
                prnt[j] = c
                if j < T:
                    prnt[j + 1] = c
                son[c] = j
                c = n
            c = prnt[c]
            if c == 0:
                return


def unpack(source, expected, fill=0):
    """Return `expected` expanded bytes and the input bytes consumed; reading past the input fails."""
    if not 0 < expected <= MAX_BYTES:
        raise AssetError('The LZHUF output size is invalid.')
    tree, at, bits, held = Tree(), 0, 0, 0

    def fetch():
        nonlocal at, bits, held
        while held <= 8:
            if at >= len(source) + 2:  # lzhuf.c reads two bytes ahead; more than that is past the stream
                raise AssetError('The LZHUF stream ends before its output is complete.')
            bits |= (source[at] if at < len(source) else 0) << (8 - held)
            at += 1
            held += 8

    def read(count):
        nonlocal bits, held
        fetch()
        value = bits >> (16 - count)
        bits = (bits << count) & 0xffff
        held -= count
        return value

    text, r, output = bytearray([fill]) * N, N - F, bytearray()
    while len(output) < expected:
        c = tree.son[R]
        while c < T:
            c = tree.son[c + read(1)]
        c -= T
        tree.update(c)
        if c < 256:
            output.append(c)
            text[r] = c
            r = (r + 1) & (N - 1)
            continue
        i = read(8)
        upper, extra = D_CODE[i], D_LEN[i] - 2
        for _ in range(extra):
            i = (i << 1) | read(1)
        start = (r - ((upper << 6) | (i & 0x3f)) - 1) & (N - 1)
        for k in range(c - 255 + THRESHOLD):
            byte = text[(start + k) & (N - 1)]
            output.append(byte)
            text[r] = byte
            r = (r + 1) & (N - 1)
    # The stream ends where its last bit was used.
    used = at - held // 8
    if used > len(source):
        raise AssetError('The LZHUF stream ends before its output is complete.')
    return bytes(output[:expected]), used
