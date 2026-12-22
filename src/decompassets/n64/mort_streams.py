"""Consecutive self-bounded MORT speech clips."""
import re

from .. import formats
from . import b1_speech, mort

LAYOUT = 'contiguous-mort-speech'
_MAX_CLIP = 1024 * 1024
_MAX_CLIPS = 4096


def _asset(start, end, clips, confidence, reason):
    return dict(offset=start, size=end-start, kind='audio', media='audio', layout=LAYOUT,
                label='Consecutive speech clips', confidence=confidence, audio_kind='speech',
                sample_count=len(clips), samples=clips, reason=reason,
                preview_settings=dict(format='auto', source='rom', offset=start))


def _ends_the_data(image, at):
    """Only erased or zero bytes follow, after at most eight bytes of tail."""
    tail = image[at+8:at+72]
    return len(tail) == 64 and tail in (bytes(64), b'\xff'*64)


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    consumed = 0
    for match in re.finditer(b'MORT', image):
        start = match.start()
        if start < consumed or start % 4:
            continue
        check()
        at = start
        clips = []
        while len(clips) < _MAX_CLIPS and at+mort.HEADER.size <= len(image):
            magic, frames, rate, words = mort.HEADER.unpack_from(image, at)
            size = words*4
            if (magic != b'MORT' or not frames or not 4000 <= rate <= 48000
                    or not mort.HEADER.size < size <= _MAX_CLIP or at+size > len(image)):
                break
            try:
                mort.decode(image[at:at+size], 1)
            except formats.AssetError:
                break
            clips.append(dict(offset=at, size=size, rate=rate, samples=frames*mort.SAMPLES_PER_FRAME,
                              codec='Factor 5 MORT', label=f'Clip {len(clips)+1}', preview_available=True))
            at += size
        if len(clips) == 1 and _ends_the_data(image, at) and clips[0]['size'] >= 4096:
            result.append(_asset(start, at, clips, 'tentative',
                                 'One MORT clip that decodes and is followed only by erased or zero bytes.'))
            # A one-entry directory: a count of one and the clip's offset from the directory.
            if image[start-8:start-4] == bytes((0, 0, 0, 1)) and image[start-3:start] == bytes((0, 0, 8)):
                result.append(dict(offset=start-8, size=8, kind='data', layout=LAYOUT, label='Speech clip directory',
                                   confidence='tentative', reason='A count of one and the offset of the clip after it.'))
            consumed = at
        elif len(clips) >= 2:
            result.append(_asset(start, at, clips, 'validated',
                                 'Consecutive MORT headers bound each clip and its first frame decodes.'))
            consumed = at
    return result


def preview(image, asset, selection):
    return b1_speech.preview(image, asset, selection)
