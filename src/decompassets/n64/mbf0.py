"""Read indexed compact MIDI sequences with their explicitly linked banks."""

import re
import struct
from itertools import islice

from .. import formats
from . import audio, compact_midi, uv_sequences

LAYOUT = 'mbf0-music-directory'


def _read(image, offset, check):
    if offset + 80 > len(image) or image[offset:offset+4] != b'MBF0':
        return None
    count = struct.unpack_from('>I', image, offset+4)[0]
    table_end = 64+16*count+16
    if not 1 <= count <= 1024 or offset+table_end > len(image):
        return None
    control, control_size, table, table_size = struct.unpack_from('>4I', image, offset+64+16*count)
    end = max(control+control_size, table+table_size)
    if (control < table_end or table < table_end or not control_size or not table_size
            or end > formats.MAX_BYTES or offset+end > len(image)
            or not (control+control_size <= table or table+table_size <= control)):
        return None
    try:
        bank = audio.bank(image, offset+control, control_end=offset+control+control_size, check=check)
    except audio.BankError:
        return None
    if not bank or not bank['samples'] or any(s['relative_offset']+s['size'] > table_size for s in bank['samples']):
        return None
    bank['corroborated'] = True
    if not audio._fits(image, bank, offset+table, [audio.MAX_HEADER_CHECKS], check):
        return None
    rows, intervals = [], set()
    events_left = 1024*1024
    for i in range(count):
        check()
        at = offset+64+i*16
        bank_id = image[at+2]
        flags, start, size = struct.unpack_from('>III', image, at+4)
        if (image[at+3] or flags not in (0, 0x07000000) or bank_id not in bank['instrument_counts']
                or start < table_end or not 0 < size <= 256*1024 or start+size > end
                or not (start+size <= control or start >= control+control_size)
                or not (start+size <= table or start >= table+table_size)):
            return None
        score = compact_midi.sequence(image[offset+start:offset+start+size])
        if score is None:
            return None
        division, events = score
        events_left -= len(events)
        if events_left < 0:
            return None
        notes = sum(e.status & 0xf0 == 0x90 and e.duration > 0 and e.data[1] > 0 for e in events)
        rows.append(dict(offset=offset+start, size=size, division=division, notes=notes, bank=bank_id))
        intervals.add((start, start+size))
    ordered = sorted(intervals)
    if any(a[1] > b[0] for a, b in zip(ordered, ordered[1:])):
        return None
    return end, offset+control, offset+table, rows, bank


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    for match in islice(re.finditer(b'MBF0', image), 128):
        check()
        offset = match.start()
        parsed = _read(image, offset, check)
        if not parsed:
            continue
        end, control, table, rows, _ = parsed
        asset = uv_sequences._asset(offset, offset+end, rows, 'Indexed music bank',
                                    'The directory links compact MIDI sequences to bounded instrument and sample banks.', control)
        asset.update(layout=LAYOUT, table_offset=table)
        result.append(asset)
    return result


def preview(image, asset, selection):
    if 'sample' not in selection:
        return uv_sequences.preview(image, asset, selection)
    index = formats.integer(selection['sample'], 'Sequence', 0, len(asset['sequences'])-1)
    parsed = _read(image, asset['offset'], lambda: None)
    if not parsed or parsed[3] != asset['sequences'] or parsed[1] != asset['control'] or parsed[2] != asset['table_offset']:
        raise formats.AssetError('The indexed music bank changed. Rescan ROM Explorer.')
    _, _, table, _, bank = parsed
    return uv_sequences.render_sequence(image, asset, index, bank, table,
                                        start_seconds=selection.get('start_seconds', 0))
