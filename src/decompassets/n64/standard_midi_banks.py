"""S1 sequence banks (libultra's ALSeqFile) whose entries are plain Standard MIDI files.

A 16 MB N64 racing game puts one between each sound bank's controls and its samples, and keeps its music in one more:
seven banks the scan left unknown, or split at every byte pair that looked like a zlib header. Their MIDI files are
format 0, but its music tool wrote a track length short of the track: each track instead runs to its end-of-track
event, within the last four bytes of its entry. Each entry is checked by parsing its whole track up to that event.
"""
import re
import struct

from . import standard_midi

LAYOUT = 's1-standard-midi-bank'
_HEADER = re.compile(rb'S1\0[\x01-\x80]')
_ROW = struct.Struct('>II')
_END = b'\xff\x2f\x00'
_TAIL = 4  # bytes an entry may hold after its end-of-track event, as entries are word-aligned


def _song(data):
    """The format-0 MIDI file in an entry, as standard_midi parses it once its track ends at its end-of-track event."""
    if len(data) < 26 or data[:4] != b'MThd' or data[14:18] != b'MTrk':
        return None
    for end in range(len(data), max(len(data)-_TAIL, 25)-1, -1):
        if data[end-3:end] == _END:
            return standard_midi.sequence(data[:18]+struct.pack('>I', end-22)+data[22:end])
    return None


def _entries(image, offset, check):
    count = int.from_bytes(image[offset+2:offset+4], 'big')
    cursor = offset+4+count*_ROW.size
    if cursor > len(image):
        return None
    rows = []
    for i in range(count):
        check()
        relative, size = _ROW.unpack_from(image, offset+4+i*_ROW.size)
        start = offset+relative
        # Each file starts where the last ends, rounded up to a word; the tool left stale bytes, not zeros, between.
        if relative != (cursor-offset+3)//4*4 or not 26 <= size <= 256*1024:
            return None
        if start+size > len(image) or not (song := _song(image[start:start+size])):
            return None
        division, events = song
        notes = sum(event.status & 0xf0 == 0x90 and event.duration > 0 and event.data[1] > 0 for event in events)
        rows.append(dict(label=f'Song {i+1}', offset=start, size=size, division=division, notes=notes))
        cursor = start+size
    return rows if any(row['notes'] for row in rows) else None


def regions(image, *, check=lambda: None, **_):
    found = []
    for match in _HEADER.finditer(image):
        offset = match.start()
        if offset % 2 or (found and offset < found[-1]['offset']+found[-1]['size']):
            continue
        rows = _entries(image, offset, check)
        if not rows:
            continue
        found.append(dict(offset=offset, size=rows[-1]['offset']+rows[-1]['size']-offset, kind='music sequence',
                          media='metadata', layout=LAYOUT, label='MIDI sequence bank', confidence='validated',
                          entries=rows,
                          reason=f'An S1 sequence bank of {len(rows)} Standard MIDI file(s), one after another: every '
                                 'track parses to its end-of-track event at the end of its entry.',
                          preview_settings=dict(format='auto', source='rom', offset=offset)))
    return found


def preview(asset):
    return dict(media='metadata', title=asset['label'],
                fields={'Songs': len(asset['entries']), 'Notes': sum(row['notes'] for row in asset['entries']),
                        'Stored bytes': asset['size']},
                note=asset['reason'], settings=asset['preview_settings'])
