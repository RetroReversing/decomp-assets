"""Contiguous rate-labelled IMA streams with bounded per-stream headers."""
import base64
import struct

from .. import formats
from .named_adpcm import _CHANGES, _STEPS

LAYOUT = 'indexed-stream-ima'
_HEADER = struct.Struct('>BBHII')
_MAX_STREAM = 16 * 1024 * 1024


def _chain(image, start, check):
    at, samples, rate = start, [], None
    while len(samples) < 4096 and at+_HEADER.size <= len(image):
        codec, flags, current_rate, size, reserved = _HEADER.unpack_from(image, at)
        if (codec != 2 or flags != 4 or not 4000 <= current_rate <= 48000 or reserved
                or not 32 <= size <= _MAX_STREAM or at+_HEADER.size+size > len(image)
                or rate is not None and rate != current_rate):
            break
        rate = current_rate
        samples.append(dict(label=f'Stream {len(samples)+1}', offset=at+_HEADER.size, size=size,
                            rate=rate, samples=size*2, codec='IMA ADPCM', preview_available=True))
        at += _HEADER.size+size
        if not len(samples) % 32:
            check()
    return (at, samples) if len(samples) >= 3 else None


def regions(image, *, check=lambda: None, **kwargs):
    found = []
    at = image.find(b'\x02\x04')
    while at >= 0:
        check()
        chain = _chain(image, at, check)
        if chain:
            end, samples = chain
            found.append(dict(offset=at, size=end-at, kind='audio', media='audio', layout=LAYOUT,
                              label='Indexed IMA audio streams', confidence='validated', audio_kind='sample bank',
                              sample_count=len(samples), samples=samples,
                              reason='Consecutive stream headers give each encoded length and sample rate.',
                              preview_settings=dict(source='rom', format='auto', offset=at)))
            at = image.find(b'\x02\x04', end)
        else:
            at = image.find(b'\x02\x04', at+2)
    return found


def decode(raw, limit, predictor=0, index=0):
    out = bytearray()
    for byte in raw:
        for nibble in (byte >> 4, byte & 15):
            step = _STEPS[index]
            delta = (step >> 3) + (step if nibble & 4 else 0) + (step >> 1 if nibble & 2 else 0) + (step >> 2 if nibble & 1 else 0)
            predictor = max(-32768, min(32767, predictor + (-delta if nibble & 8 else delta)))
            index = max(0, min(88, index + _CHANGES[nibble & 7]))
            out.extend(struct.pack('<h', predictor))
            if len(out)//2 >= limit:
                return bytes(out)
    return bytes(out)


def preview(image, asset, selection):
    index = formats.integer(selection.get('sample', 0), 'Stream', 0, len(asset['samples'])-1)
    sample = asset['samples'][index]
    start, size, rate = sample['offset'], sample['size'], sample['rate']
    if (start < _HEADER.size or start+size > len(image)
            or _HEADER.unpack_from(image, start-_HEADER.size) != (2, 4, rate, size, 0)):
        raise formats.AssetError('The audio stream changed. Scan ROM Explorer again.')
    limit = min(size*2, rate*formats.MAX_SECONDS, (formats.MAX_BYTES-44)//2)
    pcm = decode(memoryview(image)[start:start+size], limit)
    wav, details = formats.pcm(pcm, dict(format='pcm-s16le', channels=1, rate=rate, length=len(pcm)))
    details.update(format='IMA ADPCM', sample=index, original_samples=size*2,
                   truncated=len(pcm)//2 < size*2, note=asset['reason'])
    return dict(media='audio', mime='audio/wav', data_url='data:audio/wav;base64,'+base64.b64encode(wav).decode(),
                details=details, settings=dict(asset['preview_settings'], sample=index))
