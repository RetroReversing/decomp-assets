"""The built-in cheat list of a cheat cartridge, as it is kept in flash.

A header of 64 bytes that starts with `GBA_`, a word with the number of games, then for each game its name (20 letters,
padded with spaces) and its number of cheats. A cheat is a word (how many words of code in the low half, flags in the
top byte), a name of 20 letters and the code, two words a line. Every name and count must fit for a list to be accepted.
"""
from __future__ import annotations

import re
import struct

from .. import formats
from . import canvas

LAYOUT, MAGIC = 'gba-cheat-list', b'GBA_'
HEADER, NAME = 0x40, 20
MAX_GAMES, MAX_CHEATS, MAX_WORDS = 4096, 1024, 512
MASTER = 0x40  # in the flags of the `(m)` code, which a game needs for the others to work
TEXT = re.compile(rb'[\x20-\x7e]{20}')


def _word(image, at):
    if at+4 > len(image):
        raise ValueError
    return struct.unpack_from('<I', image, at)[0]


def _name(image, at):
    text = image[at:at+NAME]
    if not TEXT.fullmatch(text) or not text.strip():
        raise ValueError
    return text.decode('ascii').rstrip()


def parse(image, start):
    """([(game, [(cheat, flags, code words)])], end) of the list at `start`, or None."""
    if image[start:start+4] != MAGIC:
        return None
    try:
        count, at, games = _word(image, start+HEADER), start+HEADER+4, []
        if not 0 < count <= MAX_GAMES:
            return None
        for _ in range(count):
            game, listed, at = _name(image, at), _word(image, at+NAME), at+NAME+4
            if listed > MAX_CHEATS:
                return None
            cheats = []
            for _ in range(listed):
                head, name, at = _word(image, at), _name(image, at+4), at+4+NAME
                words = head & 0xffff
                if head >> 16 & 0xff or not 0 < words <= MAX_WORDS or words % 2 or at+4*words > len(image):
                    return None
                cheats.append((name, head >> 24, struct.unpack_from(f'<{words}I', image, at)))
                at += 4*words
            games.append((game, cheats))
    except ValueError:
        return None
    return (games, at) if any(cheats for _, cheats in games) else None


def regions(image, *, check=lambda: None):
    result = []
    for match in re.finditer(MAGIC, image):
        start = match.start()
        if start % 4:
            continue
        check()
        found = parse(image, start)
        if not found:
            continue
        games, end = found
        cheats = sum(len(listed) for _, listed in games)
        result.append(dict(offset=start, size=end-start, kind='data', layout=LAYOUT, media='metadata',
                           confidence='validated', frames=1, palettes=1, preview_settings=canvas.shown(start),
                           label=f'Cheat list ({len(games):,} games, {cheats:,} cheats)',
                           reason='Every game and cheat it counts has a name and a code of the length stated.'))
    return result


def preview(image, asset, selection):
    found = parse(image, asset['offset'])
    if not found:
        raise formats.AssetError('The cheat list changed. Scan ROM Explorer again.')
    rows = [dict(game=game, cheat=name, master='yes' if flags & MASTER else '',
                 code=' '.join(f'{word:08X}' for word in code))
            for game, cheats in found[0] for name, flags, code in cheats]
    return canvas.table(asset, 'Cheats', ['game', 'cheat', 'master', 'code'], rows, selection,
                        note='Codes are shown as the cartridge keeps them, which may be encrypted.')
