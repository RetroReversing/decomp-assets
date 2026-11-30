"""B1 controls in output-checksummed RNC streams with a unique wave table."""
import re

from .. import formats, rnc
from . import audio, iguana_archive, rnc_adpcm

LAYOUT = 'rnc-b1-audio'
_REASON = ('Output-checksummed compressed B1 controls uniquely match all ADPCM frames in the cartridge. '
           'The preview rate is adjustable; sequencing and playback pitch are separate.')


def _read(image, offset):
    if image[offset:offset+4] != b'RNC\x01' or offset + 18 > len(image):
        raise rnc.RncError('Missing compressed sound bank.')
    packed = int.from_bytes(image[offset+8:offset+12], 'big')
    if not 0 < packed <= rnc.MAX_OUTPUT or offset+18+packed > len(image):
        raise rnc.RncError('Invalid compressed sound bank extent.')
    size = 18+packed
    data = iguana_archive.unpack_program(bytes(image[offset:offset+size]))
    info = audio.bank(data, 0)
    rows = info['samples']
    if (not 8 <= len(rows) <= 512 or len({row['relative_offset'] for row in rows}) < 8
            or any(row['codec'] != 'N64 VADPCM' or row['predictors'] != 4
                                         or row['size'] % 9 not in (0, 1) for row in rows)):
        raise audio.BankError('Unsupported compressed sound controls.')
    return data, size, rows


def regions(image, *, check=lambda: None, **kwargs):
    found = []
    for hit in re.finditer(b'RNC\x01', image):
        check()
        offset = hit.start()
        try:
            _, size, rows = _read(image, offset)
        except (rnc.RncError, audio.BankError):
            continue
        base = rnc_adpcm.wave_base(image, rows, check)
        if base is None:
            continue
        samples = [dict(row, offset=base+row['relative_offset'], rate=22050,
                        label=f'Sample {i+1}', preview_available=True) for i, row in enumerate(rows)]
        found.append(dict(offset=offset, size=size, kind='audio', media='audio', layout=LAYOUT,
                          label='Compressed B1 sample bank', confidence='inferred', audio_kind='N64 sample bank',
                          table_confidence='inferred', rate_basis='Preview rate', wave_offset=base,
                          sample_count=len(samples), samples=samples, reason=_REASON,
                          preview_settings=dict(source='rom', format='auto', offset=offset)))
    return found


def preview(image, asset, selection):
    try:
        data, _, rows = _read(image, asset['offset'])
    except (KeyError, rnc.RncError, audio.BankError):
        raise formats.AssetError('The compressed sound bank changed. Rescan ROM Explorer.') from None
    base = asset.get('wave_offset')
    if len(rows) != asset.get('sample_count') or not isinstance(base, int) or rnc_adpcm.wave_base(image, rows) != base:
        raise formats.AssetError('The sound samples changed. Rescan ROM Explorer.')
    rate = formats.integer(selection.get('rate', 22050), 'Sample rate', 1000, 192000)
    listed = [dict(row, offset=base+row['relative_offset'], rate=rate) for row in rows]
    return audio.preview(image, {**asset, 'samples': listed}, selection, book_image=data)
