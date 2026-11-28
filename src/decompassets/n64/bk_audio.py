"""Bounded BK instrument banks with file-relative N64 ADPCM samples.

The bank header and instrument fields follow the audio loader's published
structures and pointer fixups: https://github.com/pmret/papermario/blob/main/src/audio.h
"""

import re
import struct

LAYOUT = 'bk-instrument-bank'


def regions(image, *, check=lambda: None, progress=lambda _: None):
    """Require every descriptor, predictor book and ADPCM frame to fit its bank."""
    result = []
    for match in re.finditer(rb'BK  ', image):
        check()
        start = match.start()
        if start % 16 or start + 0x40 > len(image):
            continue
        size = int.from_bytes(image[start+4:start+8], 'big')
        if not 0x70 <= size <= 0x1000000 or start + size > len(image):
            continue
        if image[start+12:start+16] != b'CR\0\0':
            continue
        offsets = struct.unpack_from('>16H', image, start+0x12)
        samples = []
        control_end = 0x40
        for offset in offsets:
            if not offset:
                continue
            if offset < 0x40 or offset % 16 or offset + 0x30 > size:
                break
            at = start + offset
            wave, length, _, _, _, _, book = struct.unpack_from('>7I', image, at)
            book_size = int.from_bytes(image[at+0x1c:at+0x1e], 'big')
            rate = int.from_bytes(image[at+0x20:at+0x24], 'big')
            kind = image[at+0x24]
            if (kind != 0 or not 1000 <= rate <= 192000 or not 0 < book_size <= 512 or book_size % 32
                    or book < 0x40 or book + book_size > size or wave < 0x40 or wave + length > size):
                break
            control_end = max(control_end, offset+0x30, book+book_size)
            encoded = length - length % 9
            if not encoded or any(image[start+wave+encoded:start+wave+length]):
                break
            predictors = book_size // 32
            for i in range(0, encoded, 9):
                if i % 4096 < 9:
                    check()
                if (image[start+wave+i] & 15) >= predictors:
                    break
            else:
                samples.append(dict(offset=start+wave, size=length, encoded_size=encoded, rate=rate,
                                    codec='N64 VADPCM', predictors=predictors, book_offset=start+book,
                                    samples=encoded//9*16))
                continue
            break
        else:
            if not samples or any(sample['offset'] < start+control_end for sample in samples):
                continue
            result.append(dict(offset=start, size=size, kind='audio', media='audio', layout=LAYOUT,
                               audio_kind='BK instrument bank', label='BK instrument bank', confidence='validated',
                               reason='The bounded instrument descriptors, predictor books and every ADPCM frame selector passed. Preview uses each instrument’s stored sample rate.',
                               samples=samples, sample_count=len(samples),
                               preview_settings=dict(source='rom', format='auto', offset=start)))
    return result
