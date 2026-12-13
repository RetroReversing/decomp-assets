"""Partial order-2 sample banks with compressed controls and independently checked wave padding."""
import re

from .. import formats, rnc
from . import audio

LAYOUT = 'rnc-control-samples'
_MAGIC = re.compile(b'RN[CX][\x01\x02]')
_STREAMS = 8  # most streams one control bank may be split across
_GAP = 16  # zero padding allowed between those streams
_LIMIT = 1024 * 1024
_ZERO = bytes(6)


def _next_stream(image, at):
    """Offset of a stream that follows at, after at most _GAP zero bytes, or None."""
    end = min(len(image), at+_GAP)
    while at < end and image[at] == 0 and not _MAGIC.match(image, at):at += 1
    return at if _MAGIC.match(image, at) else None


def _control(image, offset, check):
    # A game may split one control bank across consecutive 16 KiB streams (an N64
    # game with two banks of 27,600 and 18,904 bytes): the first stream alone is a
    # truncated bank, so the following streams are joined until the bank checks.
    try:
        data, packed = rnc.unpack_at(image, offset, max_output=_LIMIT, max_packed=_LIMIT)
    except rnc.RncError:
        return None
    if data[:2] != b'B1':return None
    for _ in range(_STREAMS):
        try:
            return data, packed, audio.bank(data, 0, sample_only=True, partial_samples=True, check=check)
        except audio.BankError:
            pass
        following = _next_stream(image, offset+packed)
        if following is None:return None
        try:
            more, size = rnc.unpack_at(image, following, max_output=_LIMIT, max_packed=_LIMIT)
        except rnc.RncError:
            return None
        if len(data)+len(more) > _LIMIT:return None
        data += more; packed = following+size-offset
    return None


def _wave_table(image, end, info, check):
    extents = info['extents']
    if len(extents) < 32 or extents[0][0] != 0 or any(start % 8 for start, _ in extents):return None
    gaps = []
    for (at, size), (nxt, _) in zip(extents, extents[1:]):
        gap = nxt-at-size
        if gap != (-(at+size) % 8):return None
        if gap:gaps.append((at+size, gap))
    span = max(at+size for at, size in extents)
    probes = [at for at, size in gaps if size == 6]
    if len(probes) < 8 or span > len(image):return None
    count = min(12, len(probes))
    probes = [probes[i*len(probes)//count] for i in range(count)]
    matches = []
    for base in range((end+7)&~7, len(image)-span+1, 8):
        if not base & 0xffff:check()
        if not all(image[base+p:base+p+6] == _ZERO for p in probes):continue
        if any(any(image[base+p:base+p+size]) for p,size in gaps):continue
        # Some sound records use another frame encoding despite a familiar book.
        # Keep only individually checked frames; the padding independently fixes
        # the table, and many complete samples must corroborate it.
        budget = [audio.MAX_HEADER_CHECKS]
        # Blank filler fits every frame check as silence (an N64 game's ROM tail matched a
        # 78-sound table at thousands of offsets), so an all-zero sample is no evidence.
        valid = [sample for sample in info['samples']
                 if any(image[base+sample['relative_offset']:base+sample['relative_offset']+sample['size']])
                 and audio._fits(image, dict(offset=0, size=0, samples=[sample]), base, budget, check)]
        if len(valid) >= 32 and len(valid)*2 >= len(info['samples']):
            matches.append((base, valid))
            if len(matches)>1:return None
    return matches[0] if matches else None


def regions(image, *, check=lambda: None, **kwargs):
    result = []
    for hit in _MAGIC.finditer(image):
        check()
        at = hit.start()
        control = _control(image, at, check)
        if control is None:continue
        _, packed, info = control
        table = _wave_table(image, at+packed, info, check)
        if table is None:continue
        wave, valid = table
        samples = [dict(sample, offset=wave+sample['relative_offset']) for sample in valid]
        supported = {(sample['relative_offset'], sample['size']) for sample in samples}
        reason = ('A checksum-verified compressed control bank and unique zero-padded wave table agree on every '
                  'supported ADPCM frame. Other samples need further validation.')
        result.append(dict(offset=at, size=packed, kind='audio', media='audio', audio_kind='sample bank',
                           layout=LAYOUT, label='Compressed control sample bank', confidence='validated',
                           reason=reason, samples=samples, table_offset=wave, control_size=packed,
                           unsupported_samples=len(set(info['extents'])-supported),
                           preview_settings=dict(format='auto', source='rom', offset=at)))
    return result


def preview(image, asset, selection):
    control = _control(image, asset['offset'], lambda: None)
    if control is None or control[1] != asset['control_size']:
        raise formats.AssetError('The compressed sample bank changed. Rescan ROM Explorer.')
    return audio.preview(image, asset, selection, book_image=control[0])
