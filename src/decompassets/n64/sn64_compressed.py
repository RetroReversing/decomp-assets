"""SN64 banks with compressed control and sequence directories."""
import base64
import hashlib
import re
import struct
import zlib
from itertools import islice

from .. import formats
from . import audio, sn64

LAYOUT = 'sn64-compressed-bank'
MUSIC = 'sn64-compressed-sequences'
_MAX_CONTROL = 4 * 1024 * 1024


def _inflate(data, expected):
    if not 0 < expected <= _MAX_CONTROL:
        return None
    try:
        obj = zlib.decompressobj(-15)
        result = obj.decompress(data, expected+1)
    except zlib.error:
        return None
    if len(result) != expected or not obj.eof:
        return None
    return result, len(data)-len(obj.unused_data)


def _parse(image, offset, check=lambda: None):
    if offset+sn64._HEAD.size > len(image):
        return None
    (magic, version, zero, ident, flags, packed_size, size, zero2, instruments, patches, patch_size,
     voices, voice_size, count, row_size, zero3, zero4) = sn64._HEAD.unpack_from(image, offset)
    if (magic != b'SN64' or version != 2 or zero or ident != 100 or flags != 0x1000000
            or zero2 or not 0 < instruments <= 128 or not 0 < patches <= 2048
            or not 0 < voices <= 2048 or not 0 < count <= 2048
            or (patch_size, voice_size, row_size) != (4, 20, 24)
            or not 0 < packed_size <= _MAX_CONTROL or offset+sn64._HEAD.size+packed_size > len(image)):
        return None
    start = offset+sn64._HEAD.size
    inflated = _inflate(image[start:start+packed_size], size)
    if not inflated or any(image[start+inflated[1]:start+packed_size]):
        return None
    body = inflated[0]
    records = patches*patch_size+voices*voice_size
    tables = []
    for padding in (0, 4, 8):
        begin = records+padding
        end = begin+count*row_size
        if end+8 > len(body):
            continue
        count1, reserved, loops, count2 = sn64._LOOP.unpack_from(body, end)
        books = end+8+loops*48
        if count1 == count2 == count and not reserved and books+count*sn64._BOOK.size == len(body):
            tables.append((begin, end, loops, books))
    if len(tables) != 1:
        return None
    begin, end, loops, books = tables[0]
    seq = sn64._align(start+packed_size)
    if seq+sn64._SEQUENCE_HEADER.size > len(image):
        return None
    magic, ver, zero, nseq, flag, packed_dir, raw_dir, zero2 = sn64._SEQUENCE_HEADER.unpack_from(image, seq)
    if (magic != b'SSEQ' or ver != 2 or zero or flag != 0x1000000 or zero2 or not 0 < nseq <= 2048
            or raw_dir != nseq*sn64._SEQUENCE_ENTRY.size or not 0 < packed_dir <= _MAX_CONTROL
            or seq+sn64._SEQUENCE_HEADER.size+packed_dir > len(image)):
        return None
    directory_start = seq+sn64._SEQUENCE_HEADER.size
    inflated_dir = _inflate(image[directory_start:directory_start+packed_dir], raw_dir)
    if not inflated_dir or inflated_dir[1] != packed_dir:
        return None
    rows = list(sn64._SEQUENCE_ENTRY.iter_unpack(inflated_dir[0]))
    sequence_start = directory_start+packed_dir
    sequences, sequence_end, total = [], sequence_start, 0
    for i, (tracks, flags, length, relative, reserved) in enumerate(rows):
        check()
        if (flags != 0x100 or reserved or not 0 < tracks <= 32
                or not tracks*sn64._TRACK.size <= length <= _MAX_CONTROL
                or sequence_start+relative != sequence_end):
            return None
        total += length
        if total > 32 * 1024 * 1024:
            return None
        next_offset = rows[i+1][3] if i+1 < len(rows) else min(len(image)-sequence_start, relative+_MAX_CONTROL)
        if not relative < next_offset <= len(image)-sequence_start:
            return None
        result = _inflate(image[sequence_start+relative:sequence_start+next_offset], length)
        if not result:
            return None
        used_end = sequence_start+relative+result[1]
        if i+1 < len(rows) and sequence_start+next_offset-used_end > 1:
            return None
        sequence_end = sequence_start+next_offset if i+1 < len(rows) else used_end
        sequences.append(dict(offset=sequence_start+relative, size=result[1], tracks=tracks, decoded_size=length))
    wave_base = sn64._align(sequence_end)
    if wave_base > len(image) or any(image[sequence_end:wave_base]):
        return None
    samples, previous = [], 0
    for i, (relative, length, zero, pitch, loop_id, reserved) in enumerate(sn64._WAVE.iter_unpack(body[begin:end])):
        check()
        book = books+i*sn64._BOOK.size
        order, predictors = struct.unpack_from('>II', body, book)
        encoded = length-length%9
        first, last = wave_base+relative, wave_base+relative+encoded
        if (relative != previous or not encoded or first+length > len(image) or length%9 not in (0, 1)
                or zero or reserved or order != 2 or not 0 < predictors <= 8
                or loop_id != 0xffffffff and loop_id >= loops or any(image[last:first+length])):
            return None
        if any(image[at] & 15 >= predictors for at in range(first, last, 9)):
            return None
        samples.append(dict(label=f'Sample {i+1}', codec='N64 VADPCM', offset=first, size=length,
                            encoded_size=encoded, samples=encoded//9*16, rate=22050,
                            book_offset=book+8, predictors=predictors,
                            pitch_cents=pitch if pitch < 2**31 else pitch-2**32))
        previous = relative+length
    return body, samples, seq, wave_base, sequences


def regions(image, *, check=lambda: None, **kwargs):
    result = []
    for hit in islice(re.finditer(rb'SN64\0\0\0\x02', image), 64):
        at = hit.start()
        parsed = _parse(image, at, check) if not at%16 else None
        if not parsed:
            continue
        body, samples, seq, wave_base, sequences = parsed
        common = dict(kind='audio', media='audio', layout=LAYOUT, audio_kind='sample bank',
                      confidence='validated', control=at, control_digest=hashlib.sha256(body).hexdigest(),
                      rate_basis='Preview rate', reason='Compressed SN64 controls and the paired sequence directory '
                      'bound each sample; every ADPCM frame selector and predictor table validates.')
        result.append(dict(**common, offset=at, size=seq-at, label='Compressed SN64 sample bank', samples=samples,
                           preview_settings=dict(source='rom', format='auto', offset=at)))
        for sample in samples:
            result.append(dict(**common, offset=sample['offset'], size=sample['size'], label=sample['label'],
                               samples=[sample], preview_settings=dict(source='rom', format='auto',
                                                                        offset=sample['offset'])))
        playable = music_rows(image, at, body, wave_base, samples, sequences, check)
        directory = dict(kind='music sequence', media='metadata', layout='sn64-sequences', confidence='validated',
                         label='Compressed SSEQ sequence directory', offset=seq, size=wave_base-seq,
                         sequences=sequences, reason='Every compressed sequence matches its directory extent.',
                         preview_settings=dict(source='rom', format='auto', offset=seq))
        if playable:
            directory.update(media='audio', audio_kind='indexed sample directory', layout=MUSIC,
                             control=at, control_digest=hashlib.sha256(body).hexdigest(), samples=playable)
        result.append(directory)
    return result


def preview(image, asset, selection):
    parsed = _parse(image, asset['control'])
    if not parsed or hashlib.sha256(parsed[0]).hexdigest() != asset.get('control_digest'):
        raise formats.AssetError('The compressed sound bank changed. Scan ROM Explorer again.')
    body, all_samples, *_ = parsed
    by_offset = {item['offset']: item for item in all_samples}
    samples = [by_offset.get(item['offset']) for item in asset.get('samples', [])]
    if not samples or any(item is None for item in samples):
        raise formats.AssetError('The sound records changed. Scan ROM Explorer again.')
    rate = formats.integer(selection.get('rate', 22050), 'Sample rate', 1000, 192000)
    return audio.preview(image, {**asset, 'samples': [dict(item, rate=rate) for item in samples]},
                         selection, book_image=body)


def music_rows(image, control, body, wave_base, samples, rows, check=lambda: None):
    """Offer only songs whose tracks and every referenced instrument are understood."""
    from . import sn64_music, uv_sequences
    header = image[control:control+sn64._HEAD.size]
    voices = sn64_music.programs(header+body, 0, wave_base, samples)
    if not voices:
        return []
    found = []
    for index, row in enumerate(rows):
        check()
        unpacked = _inflate(image[row['offset']:row['offset']+row['size']], row['decoded_size'])
        if not unpacked:
            continue
        raw = unpacked[0]
        local = dict(offset=0, size=len(raw), tracks=row['tracks'])
        if not int.from_bytes(raw[:2], 'big') & 0x100 or not (score := sn64_music.sequence(raw, local)):
            continue
        notes = sum(event.status & 0xf0 == 0x90 and event.duration and event.data[1] for event in score[1])
        resolved = uv_sequences.note_voices(score[1], voices)
        if (notes and uv_sequences._bank_covers([score[1]], voices)
                and any(voice and voice['gain'] for _, voice in resolved)):
            found.append(dict(offset=row['offset'], size=row['size'], sequence=index, codec='SSEQ',
                              label=f'Sequence {index}', preview_available=True))
    return found


def preview_music(image, asset, selection):
    from . import compact_midi_render, sn64_music, uv_sequences
    index = formats.integer(selection.get('sample', 0), 'Sequence', 0, len(asset['samples'])-1)
    parsed = _parse(image, asset['control'])
    if not parsed or hashlib.sha256(parsed[0]).hexdigest() != asset.get('control_digest'):
        raise formats.AssetError('The compressed sound bank changed. Scan ROM Explorer again.')
    body, samples, seq, wave_base, rows = parsed
    voices = sn64_music.programs(image[asset['control']:asset['control']+sn64._HEAD.size]+body,
                                 0, wave_base, samples)
    entry = asset['samples'][index]
    number = entry['sequence']
    if (seq != asset['offset'] or not voices or number >= len(rows)
            or rows[number]['offset'] != entry['offset'] or rows[number]['size'] != entry['size']):
        raise formats.AssetError('The sequence directory changed. Scan ROM Explorer again.')
    row = rows[number]
    unpacked = _inflate(image[row['offset']:row['offset']+row['size']], row['decoded_size'])
    raw = unpacked[0] if unpacked else b''
    score = sn64_music.sequence(raw, dict(offset=0, size=len(raw), tracks=row['tracks'])) if raw else None
    if not score or not uv_sequences._bank_covers([score[1]], voices):
        raise formats.AssetError('The sequence data changed. Scan ROM Explorer again.')
    pcm, stats = compact_midi_render.render(image, wave_base, score[0], score[1],
                                            uv_sequences.note_voices(score[1], voices), book_image=body,
                                            start_seconds=selection.get('start_seconds', 0))
    payload, details = formats.pcm(pcm, dict(format='pcm-s16le', channels=2,
                                              rate=compact_midi_render.RATE, length=len(pcm)))
    details.update(stats, format='SSEQ', sample=index,
                   note='Single-pass sample-backed preview. Envelopes, held-note bends and repeated loops can differ.')
    return dict(media='audio', mime='audio/wav', details=details,
                data_url='data:audio/wav;base64,'+base64.b64encode(payload).decode(),
                settings=dict(asset['preview_settings'], sample=index))
