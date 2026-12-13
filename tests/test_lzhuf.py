"""LZHUF streams built here by a small encoder that keeps the same adaptive tree the decoder does."""
import pytest

from decompassets.formats import AssetError
from decompassets.lzhuf import P_CODE, P_LEN, THRESHOLD, F, N, R, T, Tree, unpack


def pack(data, fill=0):
    tree, bits, out = Tree(), [], bytearray()

    def symbol(c):
        # As lzhuf.c's EncodeChar: a node's parity is the side it hangs from, up to the root.
        path, node = [], tree.prnt[c + T]
        while True:
            path.append(node & 1)
            node = tree.prnt[node]
            if node == R:
                break
        bits.extend(reversed(path))
        tree.update(c)

    text, r, i = bytearray([fill]) * N, N - F, 0
    while i < len(data):
        best = (0, 0)
        for back in range(1, N - F):
            length = 0
            while length < min(F, len(data) - i) and text[(r - back + length) & (N - 1)] == data[i + length] \
                    and back > length:
                length += 1
            if length > best[0]:
                best = (length, back)
        length, back = best
        if length > THRESHOLD:
            symbol(255 - THRESHOLD + length)
            position = back - 1
            upper = position >> 6
            bits.extend(int(b) for b in format(P_CODE[upper] >> (8 - P_LEN[upper]), f'0{P_LEN[upper]}b'))
            bits.extend(int(b) for b in format(position & 0x3f, '06b'))
        else:
            length = 1
            symbol(data[i])
        for b in data[i:i + length]:
            text[r] = b
            r = (r + 1) & (N - 1)
        i += length
    bits += [0] * (-len(bits) % 8)
    for k in range(0, len(bits), 8):
        out.append(int(''.join(map(str, bits[k:k + 8])), 2))
    return bytes(out)


def test_literals_and_matches_expand_and_report_what_they_consumed():
    data = b'Puzzle bubbles: ' + bytes(range(64)) + b'pop pop pop pop pop pop pop!' * 20 + bytes(300)
    stream = pack(data)
    assert unpack(stream + b'\xff' * 8, len(data)) == (data, len(stream))


def test_the_window_fill_is_the_callers_choice():
    data = b'   spaces at the start match the window lzhuf.c fills' * 3
    assert unpack(pack(data, fill=0x20), len(data), fill=0x20)[0] == data


def test_truncated_streams_and_absurd_sizes_are_refused():
    stream = pack(b'not enough bytes here ' * 40)
    with pytest.raises(AssetError):
        unpack(stream[:len(stream) // 2], 880)
    with pytest.raises(AssetError):
        unpack(stream, 0)
