"""Output-checked RNC resources containing bounded 8-bit FLC animations.

The standard FLC chunk layout is documented at https://www.compuphase.com/flic.htm.
"""
import base64
import hashlib
import re
import struct

from .. import formats, rnc
from . import iguana_archive

LAYOUT = 'rnc-flc-animation'
_MAX_SOURCE = 1024 * 1024
_MAX_EXPANDED = 64 * 1024 * 1024
_MAX_PIXELS = 1024 * 1024
_MAX_WORK = 16 * 1024 * 1024


class InvalidFlc(ValueError):
    pass


class Reader:
    def __init__(self, data):
        self.data = data
        self.at = 0

    def take(self, size):
        if size < 0 or size > len(self.data)-self.at:
            raise InvalidFlc
        result = self.data[self.at:self.at+size]
        self.at += size
        return result

    def byte(self):
        return self.take(1)[0]

    def signed(self):
        n = self.byte()
        return n if n < 128 else n-256

    def word(self):
        return int.from_bytes(self.take(2), 'little')


def _colors(data, palette, shift):
    src = Reader(data)
    index = 0
    for _ in range(src.word()):
        index += src.byte()
        count = src.byte() or 256
        if index+count > 256:
            raise InvalidFlc
        colors = src.take(count*3)
        if shift and any(v > 63 for v in colors):
            raise InvalidFlc
        palette[3*index:3*(index+count)] = bytes(v << shift for v in colors)
        index += count


def _run(data, pixels, width, height):
    src = Reader(data)
    for y in range(height):
        src.byte()  # FLC's legacy packet count is advisory.
        x = 0
        while x < width:
            count = src.signed()
            if not count or x+abs(count) > width:
                raise InvalidFlc
            run = bytes([src.byte()])*count if count > 0 else src.take(-count)
            pixels[y*width+x:y*width+x+len(run)] = run
            x += len(run)


def _delta(data, pixels, width, height):
    src = Reader(data)
    lines = src.word()
    y = 0
    while lines:
        opcode = src.word()
        kind = opcode >> 14
        if kind == 3:
            y += 0x10000-opcode
            if y >= height:
                raise InvalidFlc
            continue
        if kind == 2:
            if y >= height:
                raise InvalidFlc
            pixels[(y+1)*width-1] = opcode & 255
            continue
        if kind == 1 or y >= height:
            raise InvalidFlc
        x = 0
        for _ in range(opcode):
            x += src.byte()
            count = src.signed()
            size = abs(count)*2
            if x+size > width:
                raise InvalidFlc
            run = src.take(size) if count >= 0 else src.take(2)*(-count)
            pixels[y*width+x:y*width+x+size] = run
            x += size
        y += 1
        lines -= 1


def decode(data, wanted=None):
    """Validate every frame and return one RGBA frame plus file metadata."""
    if len(data) < 128:
        raise InvalidFlc
    size, magic, count, width, height, depth, flags, delay = struct.unpack_from('<I6HI', data)
    if (size != len(data) or magic != 0xaf12 or depth != 8 or flags not in (0, 3)
            or not 1 <= count <= 256 or not 1 <= width <= 1024 or not 1 <= height <= 1024
            or width*height > _MAX_PIXELS or width*height*count > _MAX_WORK):
        raise InvalidFlc
    if wanted is not None and not 0 <= wanted < count:
        raise InvalidFlc
    pixels, palette = bytearray(width*height), bytearray(768)
    pos, frames, result, initialized, colored = 128, 0, None, False, False
    while pos < len(data):
        if pos+6 > len(data):
            raise InvalidFlc
        length, kind = struct.unpack_from('<IH', data, pos)
        if length < 6 or length > len(data)-pos:
            raise InvalidFlc
        end = pos+length
        if kind == 0xf100 and frames == 0:
            pos = end
            continue
        if kind != 0xf1fa or length < 16 or frames > count:
            raise InvalidFlc
        chunks = int.from_bytes(data[pos+6:pos+8], 'little')
        if chunks > 128 or any(data[pos+10:pos+16]):
            raise InvalidFlc
        sub = pos+16
        for _ in range(chunks):
            if sub+6 > end:
                raise InvalidFlc
            n, typ = struct.unpack_from('<IH', data, sub)
            if n < 6 or n > end-sub:
                raise InvalidFlc
            payload = data[sub+6:sub+n]
            if typ in (4, 11):
                _colors(payload, palette, 2 if typ == 11 else 0)
                colored = True
            elif typ == 15:
                _run(payload, pixels, width, height)
                initialized = True
            elif typ == 7 and initialized:
                _delta(payload, pixels, width, height)
            elif typ == 16 and len(payload) in (width*height, width*height+1):
                pixels[:] = payload[:width*height]
                initialized = True
            elif typ == 13 and not payload:
                pixels[:] = bytes(width*height)
                initialized = True
            elif typ != 18:
                raise InvalidFlc
            sub += n
        if sub != end or not initialized or not colored:
            raise InvalidFlc
        if frames == wanted:
            result = bytes(channel for value in pixels for channel in (*palette[3*value:3*value+3], 255))
        frames += 1
        pos = end
    if frames not in (count, count+1):
        raise InvalidFlc
    return dict(width=width, height=height, frames=count, delay_ms=delay), result


def _read(image, at):
    if type(at) is not int or at < 0 or at+18 > len(image) or image[at:at+4] != b'RNC\x01':
        raise InvalidFlc
    expanded, packed = struct.unpack_from('>II', image, at+4)
    if (not 128 <= expanded <= _MAX_SOURCE or not 0 < packed <= _MAX_SOURCE
            or packed > len(image)-at-18):
        raise InvalidFlc
    length = 18+packed
    try:
        data = iguana_archive.unpack_program(bytes(image[at:at+length]))
    except rnc.RncError:
        raise InvalidFlc from None
    return data, length


def regions(image, *, check=lambda: None, **kwargs):
    result, budget = [], 0
    for hit in re.finditer(b'RNC\x01', image):
        check()
        at = hit.start()
        if at+18 > len(image):
            continue
        expanded = int.from_bytes(image[at+4:at+8], 'big')
        if not 128 <= expanded <= _MAX_SOURCE:
            continue
        budget += expanded
        if budget > _MAX_EXPANDED:
            break
        try:
            data, size = _read(image, at)
            info, _ = decode(data)
        except (InvalidFlc, struct.error):
            continue
        result.append(dict(offset=at, size=size, kind='image', media='image', layout=LAYOUT,
                           label='Compressed FLC animation', confidence='validated', palettes=1, **info,
                           digest=hashlib.sha256(image[at:at+size]).hexdigest(),
                           reason='Output-checked RNC data contains a complete bounded FLC animation.',
                           preview_settings=dict(source='rom', format='auto', offset=at, frame=0,
                                                 width=info['width'], height=info['height'],
                                                 display_format='FLC animation')))
    return result


def preview(image, asset, selection):
    try:
        data, size = _read(image, asset['offset'])
        if (size != asset['size'] or hashlib.sha256(image[asset['offset']:asset['offset']+size]).hexdigest()
                != asset['digest']):
            raise InvalidFlc
        index = formats.integer(selection.get('frame', 0), 'Frame', 0, asset['frames']-1)
        for key in ('palette', 'mip'):
            formats.integer(selection.get(key, 0), key.capitalize(), 0, 0)
        info, rgba = decode(data, index)
        if any(info[k] != asset[k] for k in ('width', 'height', 'frames', 'delay_ms')):
            raise InvalidFlc
    except (InvalidFlc, KeyError, TypeError, struct.error):
        raise formats.AssetError('The compressed animation changed. Rescan ROM Explorer.') from None
    png = formats._png(info['width'], info['height'], rgba)
    return dict(media='image', mime='image/png', data_url='data:image/png;base64,'+base64.b64encode(png).decode(),
                details=dict(width=info['width'], height=info['height'], format='FLC animation',
                             frame=index, frames=info['frames'], delay_ms=info['delay_ms'],
                             note='Embedded animation; runtime use and transparency are not established.'),
                settings=dict(asset['preview_settings'], frame=index))
