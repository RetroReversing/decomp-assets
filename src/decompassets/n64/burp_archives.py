"""`Burp` archives of raw-deflate and stored members.

The header is the magic and a member count, then 20-byte records: unpacked size, packed size, name offset (0 for none),
data offset and a flag word (0x04000000 for raw deflate, 0 for stored), all offsets from the magic. An N64 action game
keeps ~9 MB of its levels and objects in 52 of them; only the members its captured graphics tasks reached were mapped
(runtime_burp_models), and the rest showed as unknown.
"""
from __future__ import annotations

import struct
import zlib

from .extent_tables import content

LAYOUT = 'burp-archive'
_DEFLATE = 0x04000000
_MAX = 16 * 1024 * 1024


def _name(image, at):
    """(name, end) of a name entry: 'I', the name's length plus two, then the NUL-terminated name."""
    if at+2 > len(image) or image[at] != 0x49 or image[at+1] < 2:
        return None
    end = at+image[at+1]+1
    if end > len(image):
        return None
    text = image[at+2:end]
    if not text:
        return '', end
    if text[-1] or not all(32 <= byte < 127 for byte in text[:-1]):
        return None
    return text[:-1].decode(), end


def _inflates(image, at, packed, size):
    decoder = zlib.decompressobj(-15)
    try:
        data = decoder.decompress(image[at:at+packed], size+1)
    except zlib.error:
        return False
    return decoder.eof and not decoder.unused_data and len(data) == size


def archive(image, base, check=lambda: None):
    """(header size, members, names extent or None) of the archive at `base`, or None.

    Every member must be in order inside the image, every name entry well formed and every compressed member must
    inflate to its recorded size.
    """
    if base+8 > len(image):
        return None
    count = int.from_bytes(image[base+4:base+8], 'big')
    header = 8+20*count
    if not 2 <= count <= 4096 or base+header > len(image):
        return None
    members, names, last = [], [], header
    for index in range(count):
        size, packed, name, offset, flags = struct.unpack_from('>5I', image, base+8+20*index)
        text = ''
        if name:
            entry = _name(image, base+name)
            if entry is None:
                return None
            text = entry[0]
            names.append((base+name, entry[1]))
        if not size and not packed:
            continue
        if (flags not in (0, _DEFLATE) or size > _MAX or packed > _MAX or not size or not packed
                or offset < last or base+offset+packed > len(image) or (not flags and size != packed)):
            return None
        check()
        if flags and not _inflates(image, base+offset, packed, size):
            return None
        members.append((offset, packed, size, flags, text))
        last = offset+packed
    if not members:
        return None
    return header, members, (min(a for a, _ in names), max(b for _, b in names)) if names else None


def _padded(image, start, size):
    """`size` grown over the zero bytes that align the next member."""
    end = start+size
    aligned = (end+3) & ~3
    return aligned-start if aligned <= len(image) and not any(image[end:aligned]) else size


def regions(image, *, check=lambda: None):
    found, position = [], 0
    while (base := image.find(b'Burp', position)) >= 0:
        position = base+4
        if base % 4:
            continue
        check()
        parsed = archive(image, base, check)
        if parsed is None:
            continue
        header, members, names = parsed
        found.append(dict(offset=base, size=header, kind='data', layout=LAYOUT, confidence='validated',
                          label=f'Archive directory ({len(members):,} files)',
                          reason='Every record places a file in order, and every compressed one inflates to its size.'))
        for offset, packed, size, flags, name in members:
            how = f'raw deflate, {size:,} bytes unpacked' if flags else 'stored'
            kind = 'data' if flags else content(image, base+offset)[0]
            found.append(dict(offset=base+offset, size=_padded(image, base+offset, packed), kind=kind,
                              layout=LAYOUT, confidence='validated',
                              label=f'Archive file {name}' if name else 'Archive file',
                              reason=f'A Burp archive record places this file here ({how}).'))
        if names:
            found.append(dict(offset=names[0], size=_padded(image, names[0], names[1]-names[0]), kind='strings',
                              layout=LAYOUT, confidence='validated', label='Archive file names',
                              reason='The name entries the archive records point at.'))
    return found
