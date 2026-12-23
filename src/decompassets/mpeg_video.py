"""MPEG-1/2 video elementary streams (.m1v/.m2v) stored whole, as games that play their own movies keep them.

A stream is recognised only when its sequence header is sane and every start code up to its sequence end code
is one a video elementary stream may hold, with at least one picture and one slice.
"""
import re

# picture, slices, user data, sequence header, extension, sequence end, group of pictures
ALLOWED = frozenset((0x00, *range(0x01, 0xB0), 0xB2, 0xB3, 0xB5, 0xB7, 0xB8))
MAX_STREAM = 16 * 1024 * 1024
MAX_STREAMS = 4096
MAX_DIMENSION = 1920
START = re.compile(rb'\x00\x00\x01(.)', re.DOTALL)


def _header(image, at):
    """(width, height) of a plausible sequence header at `at`, or None."""
    head = image[at + 4:at + 12]
    if len(head) < 8 or not head[6] & 0x20:  # the marker bit after the bit rate
        return None
    width, height = head[0] << 4 | head[1] >> 4, (head[1] & 15) << 8 | head[2]
    aspect, rate = head[3] >> 4, head[3] & 15
    if not (16 <= width <= MAX_DIMENSION and 16 <= height <= MAX_DIMENSION and 1 <= aspect <= 14 and 1 <= rate <= 8):
        return None
    return width, height


def stream(image, at, *, check=lambda: None):
    """The stream that begins at `at`: dict(size, width, height, pictures), or None."""
    dimensions = _header(image, at)
    if not dimensions:
        return None
    pictures = slices = 0
    for count, match in enumerate(START.finditer(image, at + 4, min(len(image), at + MAX_STREAM))):
        if count % 4096 == 0:
            check()
        code = match[1][0]
        if code not in ALLOWED:
            return None
        if code == 0:
            pictures += 1
        elif code < 0xB0:
            if not pictures:
                return None
            slices += 1
        elif code == 0xB7:
            if not slices:
                return None
            return dict(size=match.end() - at, width=dimensions[0], height=dimensions[1], pictures=pictures)
    return None


def regions(image, *, check=lambda: None, **kwargs):
    result, cursor = [], 0
    while len(result) < MAX_STREAMS:
        at = image.find(b'\x00\x00\x01\xb3', cursor)
        if at < 0:
            break
        check()
        found = stream(image, at, check=check)
        if not found:
            cursor = at + 4
            continue
        width, height = found['width'], found['height']
        result.append(dict(offset=at, size=found['size'], kind='compressed', layout='mpeg-video',
                           provider='mpeg-video', label=f'MPEG video · {width}×{height}', confidence='validated',
                           resource_fields=found,
                           reason='A sane sequence header, then only video start codes, with pictures and slices, '
                                  'up to the sequence end code.'))
        cursor = at + found['size']
    return result
