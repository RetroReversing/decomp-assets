"""Bounded directory of sized and aligned Iguana cartridge members."""

import re
import struct
from functools import lru_cache

from .. import rnc

_START = re.compile(rb'CODE\.BIN\x00')
_CHUNKED_START = re.compile(rb'bin/[A-Za-z0-9_./-]{1,96}/ingame\.bin\x00', re.I)
_FRONTEND_START = re.compile(rb'bin/frontend\.bin\x00', re.I)
_END = bytes.fromhex('ffffffff')
_NAME = re.compile(rb'[!-~]{1,120}\x00')
_MAX_MEMBERS = 1024


def _directory(image, start, *, aligned, chunked=False, frontend=False):
    cursor = start
    members = []
    for _ in range(_MAX_MEMBERS):
        if image[cursor:cursor+4] == _END:
            payload = cursor+4
            if aligned and not chunked:
                if image[payload:payload+4] not in (b'make', bytes(4)):
                    return None
                payload += 4
            elif image[payload:payload+4] != b'RNC\x01':
                payload = (payload+3)&~3
            break
        if cursor+8 > len(image):
            return None
        size, = struct.unpack_from('>I', image, cursor)
        field = _NAME.match(image, cursor+4, min(len(image), cursor+125))
        if not field or not size or (aligned and size%4):
            return None
        name = field[0][:-1].lower().replace(b'\\', b'/')
        next_entry = (field.end()+3)&~3 if aligned else field.end()
        if any(image[field.end():next_entry]):
            return None
        members.append((name,size))
        cursor = next_entry
    else:
        return None
    if len(members)<4 or payload+18>len(image):
        return None
    if chunked:
        layout = rnc.chunked(image, payload)
        if (not layout or not members[0][0].startswith(b'bin/')
                or not members[0][0].endswith(b'/ingame.bin') or layout['end'] > payload+members[0][1]):
            return None
    else:
        if image[payload:payload+4] != b'RNC\x01':
            return None
        packed, = struct.unpack_from('>I', image, payload+8)
        valid_sizes = {(packed+21)&~3}
        if frontend:
            valid_sizes.add((packed+19)&~1)
        if (members[0][0] != (b'bin/frontend.bin' if frontend else b'code.bin')
                or members[0][1] not in valid_sizes
                or (members[0][1] != ((packed+21)&~3)
                    and any(image[payload+18+packed:payload+members[0][1]]))):
            return None
        if frontend and (len(members) < 2 or members[1][0] != b'bin/ingame.bin'):
            return None
    files = {}
    ambiguous = set()
    for name, size in members:
        if payload+size > len(image):
            return None
        if name in files:
            ambiguous.add(name)
        files[name]=(payload,payload+size)
        payload+=size
    result = {name:span for name,span in files.items() if name not in ambiguous}
    if frontend:
        required = (b'bin/frontend.bin', b'bin/ingame.bin')
        if any(name not in result for name in required):
            return None
        if not any(all(name in result for name in pair) for pair in (
                (b'sound/music.ctj', b'sound/music.tbj'),
                (b'audio/music.ctl', b'audio/music.tbl'))):
            return None
        # A second independently checked program distinguishes this directory
        # from incidental filenames; some copies have a stale packed checksum.
        try:
            for name in required:
                lo, hi = result[name]
                unpack_program(bytes(image[lo:hi]))
        except rnc.RncError:
            return None
    return result


def directories(image, *, check=lambda:None):
    for hit in _START.finditer(image):
        check()
        start = hit.start()-4
        if start>=0 and not start%4:
            result = _directory(image,start,aligned=True) or _directory(image,start,aligned=False)
            if result:
                yield result
    for hit in _CHUNKED_START.finditer(image):
        check()
        start = hit.start()-4
        if start>=0 and not start%4:
            result = _directory(image, start, aligned=True, chunked=True)
            if result:
                yield result
    for hit in _FRONTEND_START.finditer(image):
        check()
        start = hit.start()-4
        if start >= 0 and not start%4:
            result = _directory(image, start, aligned=False, frontend=True)
            if result:
                yield result


@lru_cache(maxsize=2)
def unpack_program(member):
    # The archive's program member can carry a stale packed CRC. Require the
    # exact expanded length and CRC before using any embedded references.
    size, packed = rnc._method1_header(member, rnc.MAX_OUTPUT)
    data = rnc._method1(member[18:18+packed],size)
    if rnc.crc16(data) != int.from_bytes(member[12:14],'big'):
        raise rnc.RncError('Iguana program output checksum differs')
    return bytes(data)
