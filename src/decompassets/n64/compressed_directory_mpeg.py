"""MPEG audio entries in an offset directory stored in a compressed data block."""
import struct
import zlib

from . import rzip_audio

LAYOUT = 'compressed-directory-mpeg'
MAX_EXPANDED = 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_SLOT = 4 * 1024 * 1024


def _inflate(image, offset):
    if offset+5 > len(image) or image[offset:offset+2] != b'\x11\x73':
        return None
    size = int.from_bytes(image[offset+2:offset+5], 'big')
    if not 128 <= size <= MAX_EXPANDED:
        return None
    decoder = zlib.decompressobj(-15)
    try:
        raw = decoder.decompress(image[offset+5:min(len(image), offset+5+MAX_EXPANDED)], size+1)
    except zlib.error:
        return None
    return raw if decoder.eof and len(raw) == size else None


def _directories(data, image, check):
    for at in range(0, len(data)-68, 4):
        if at % 0x10000 == 0:
            check()
        if data[at:at+4] != bytes(4):
            continue
        first, second = struct.unpack_from('>II', data, at+4)
        if not 0x1000 <= first < second <= len(image) or first % 16 or second % 16:
            continue
        offsets = [first, second]
        cursor = at+12
        while cursor+4 <= len(data) and len(offsets) < 8192:
            value = struct.unpack_from('>I', data, cursor)[0]
            cursor += 4
            if value == 0:
                break
            if value < offsets[-1] or value > len(image) or value % 16:
                break
            offsets.append(value)
        else:
            continue
        if value != 0 or len(offsets) < 16:
            continue
        samples = []
        for start, end in zip(offsets, offsets[1:]):
            if not 0 < end-start <= MAX_SLOT or image[start:start+1] != b'\xff':
                continue
            found = rzip_audio.stream(memoryview(image)[start:end])
            if found and end-start-found['consumed'] < 16 and not any(image[start+found['consumed']:end]):
                samples.append(dict(offset=start, size=found['consumed'], codec='MPEG Layer III',
                                    rate=found['rate'], samples=found['samples'], preview_available=True))
        if len(samples) >= 3:
            yield at, samples


def regions(image, *, check=lambda: None, progress=lambda _: None, **kwargs):
    result, cursor, expanded, seen = [], 0, 0, set()
    while True:
        at = image.find(b'\x11\x73', cursor)
        if at < 0:
            break
        cursor = at+2
        check()
        raw = _inflate(image, at)
        if raw is None:
            continue
        expanded += len(raw)
        if expanded > MAX_TOTAL:
            break
        for _, samples in _directories(raw, image, check):
            key = tuple(sample['offset'] for sample in samples)
            if key in seen:
                continue
            seen.add(key)
            start = samples[0]['offset']
            end = samples[-1]['offset'] + samples[-1]['size']
            result.append(dict(offset=start, size=end-start, kind='audio', media='audio', layout=LAYOUT,
                audio_kind='indexed sample directory', label=f'{len(samples)} MPEG streams',
                confidence='validated', samples=samples, sample_count=len(samples),
                reason='A compressed offset directory bounds streams with consecutive MPEG Layer III frames.',
                preview_settings=dict(format='auto', source='rom', offset=start)))
    return result


def preview(image, asset, selection):
    return rzip_audio.preview(image, asset, selection)
