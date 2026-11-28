"""Rate-labelled SBNK sample banks with independently framed predictive audio."""
import struct

from .. import formats
from .named_adpcm import _STEPS

LAYOUT = 'sbnk-predictive-audio'
_MAGIC = b'SBNKBB2!N64!'
_BLOCK = 192
_SAMPLES = 368
_MAX_BANKS = 128
_MAX_ENTRIES = 4096
_MAX_BLOCKS = 65536
_COEFFICIENTS = ((0, 0), (256, 0), (384, -128), (512, -256))
_CHANGES = (-1, -1, -1, -1, 2, 4, 6, 8, 10, 8, 6, 4, 2, -1, -1, -1)


def bank(image, offset, *, check=lambda: None):
    """Validate the entire directory and each independently decodable block."""
    if offset < 0 or offset + 20 > len(image) or image[offset:offset+12] != _MAGIC:
        return None
    version, count = struct.unpack_from('>II', image, offset+12)
    if version != 2 or not 1 <= count <= _MAX_ENTRIES or offset+20+count*16 > len(image):
        return None
    expected = 20+count*16
    total_blocks = 0
    samples = []
    for i in range(count):
        if not i % 32:
            check()
        kind, flags, rate, blocks, declared, loop, relative = struct.unpack_from('>BBHHHII', image, offset+20+i*16)
        if (kind != 2 or flags not in (0, 2) or not 4000 <= rate <= 48000 or not blocks
                or relative != expected or offset+relative+blocks*_BLOCK > len(image)):
            return None
        total_blocks += blocks
        if total_blocks > _MAX_BLOCKS:
            return None
        actual = 0
        start = offset+relative
        for j in range(blocks):
            if not j % 256:
                check()
            at = start+j*_BLOCK
            frames = int.from_bytes(image[at:at+2], 'big')
            if not 2 <= frames <= _SAMPLES or j < blocks-1 and frames != _SAMPLES or image[at+6] > 88:
                return None
            actual += frames
        if actual & 0xffff != declared:
            return None
        size = blocks*_BLOCK
        samples.append(dict(label=f'Sample {i+1}', offset=start, size=size, samples=actual, rate=rate,
                            codec='SBNK predictive ADPCM', preview_available=True, index=i, loop=loop))
        expected += size
    return expected, samples


def regions(image, *, check=lambda: None, **kwargs):
    """Expose only banks whose complete sample tables and frames validate."""
    result = []
    pos = found = 0
    while found < _MAX_BANKS and (offset := image.find(_MAGIC, pos)) >= 0:
        pos = offset+1
        check()
        if not (parsed := bank(image, offset, check=check)):
            continue
        size, samples = parsed
        reason = ('The bank directory supplies each sample extent and rate; every predictive block validates. '
                  'A decoded block was checked against the game. Loop playback and mixing are separate.')
        common = dict(kind='audio', media='audio', audio_kind='sample bank', layout=LAYOUT,
                      confidence='validated', reason=reason, bank_offset=offset)
        result.append(dict(common, offset=offset, size=size, label='SBNK sample bank', samples=samples,
                           preview_settings=dict(source='rom', format='auto', offset=offset)))
        for sample in samples:
            result.append(dict(common, offset=sample['offset'], size=sample['size'], label=sample['label'],
                               samples=[sample], sample_index=sample['index'],
                               preview_settings=dict(source='rom', format='auto', offset=sample['offset'])))
        found += 1
        pos = offset+size
    return result


def decode_block(data):
    """Return little-endian PCM for one checked 192-byte block."""
    if len(data) != _BLOCK:
        raise ValueError('Invalid block size')
    count, first, second, step = struct.unpack_from('>HhhB', data)
    if not 2 <= count <= _SAMPLES or step > 88:
        raise ValueError('Invalid block header')
    selector = first & 3
    first &= ~3
    c0, c1 = _COEFFICIENTS[selector]
    out = bytearray(struct.pack('<hh', first, second))
    for i in range(count-2):
        byte = data[7+i//2]
        nibble = byte >> 4 if not i % 2 else byte & 15
        signed = nibble-16 if nibble >= 8 else nibble
        value = max(-32768, min(32767, ((second*c0+first*c1) >> 8) + signed*_STEPS[step]))
        out.extend(struct.pack('<h', value))
        step = max(0, min(88, step+_CHANGES[nibble]))
        first, second = second, value
    return bytes(out)


def preview(image, asset, selection):
    parsed = bank(image, asset.get('bank_offset', -1))
    if not parsed:
        raise formats.AssetError('The SBNK sound bank changed. Scan ROM Explorer again.')
    _, samples = parsed
    if 'sample_index' in asset:
        index = asset['sample_index']
    else:
        index = formats.integer(selection.get('sample', 0), 'Sample', 0, len(samples)-1)
    if not isinstance(index, int) or not 0 <= index < len(samples):
        raise formats.AssetError('Choose a sample from this sound bank.')
    sample = samples[index]
    if 'sample_index' in asset and (sample['offset'], sample['size']) != (asset['offset'], asset['size']):
        raise formats.AssetError('The SBNK sample changed. Scan ROM Explorer again.')
    limit = min(sample['samples'], sample['rate']*formats.MAX_SECONDS, (formats.MAX_BYTES-44)//2)
    pcm = bytearray()
    for at in range(sample['offset'], sample['offset']+sample['size'], _BLOCK):
        pcm.extend(decode_block(image[at:at+_BLOCK]))
        if len(pcm) >= 2*limit:
            break
    pcm = bytes(pcm[:2*limit])
    result = formats.preview(pcm, dict(format='pcm-s16le', channels=1, rate=sample['rate'], length=len(pcm)))
    result['details'].update(sample=index, codec=sample['codec'], original_samples=sample['samples'],
                             truncated=len(pcm)//2 < sample['samples'], note=asset['reason'])
    result['settings'] = dict(asset['preview_settings'], sample=index if 'sample_index' not in asset else 0)
    return result
