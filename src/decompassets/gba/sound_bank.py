"""A sound bank kept as one block of self-relative sections: instruments, sound effects, songs and samples.

Eight words open it: where each section starts, counted from the block's own start. The first is always 0x20, the
table of instrument offsets that follows the header; word 3 is the sound effects (a count, then 8 bytes each, the
first halfword naming an instrument), word 6 the songs (a count, then their offsets) and word 7 the samples (their
offsets). A sample is a 16-byte header (length, loop start or all ones, rate with the key it sounds at, zero) and
signed 8-bit PCM. The samples are what proves a bank: each one's length must reach exactly the next offset.
The driver's name is not known: games that use it carry no version string.
"""
import struct

from .. import formats

HEADER, INSTRUMENTS, EFFECTS = 'gba-sound-bank-header', 'gba-sound-bank-instruments', 'gba-sound-bank-effects'
SONG_TABLE, SONG = 'gba-sound-bank-song-table', 'gba-sound-bank-song'
SAMPLE_TABLE, SAMPLE = 'gba-sound-bank-sample-table', 'gba-sound-bank-sample'
FIRST_SECTION = 0x20
MAX_ENTRIES = 4096
NO_LOOP = 0xFFFFFFFF


def _table(image, at, count, end):
    """`count` words at `at`, or None if they do not fit before `end`."""
    if not 0 <= count <= MAX_ENTRIES or at + 4*count > end:
        return None
    return list(struct.unpack_from(f'<{count}I', image, at))


def _rising(offsets):
    return all(a < b for a, b in zip(offsets, offsets[1:]))


def bank(image, at):
    """The sections of the bank that starts at `at`, or None."""
    room = len(image) - at
    if room < 2*FIRST_SECTION or at % 4:
        return None
    first, second, third, effects, _, _, songs, samples = struct.unpack_from('<8I', image, at)
    if (first != FIRST_SECTION or not first < second <= third <= effects <= songs < samples < room
            or any(word % 4 for word in (second, third, effects, songs, samples))):
        return None
    # Instruments: offsets that rise from the end of their own table to the next section.
    lowest = struct.unpack_from('<I', image, at+first)[0]
    if lowest % 4 or not first < lowest < second:
        return None
    instruments = _table(image, at+first, (lowest-first)//4, at+second)
    if not instruments or not _rising(instruments) or instruments[-1] >= second:
        return None
    count = struct.unpack_from('<I', image, at+effects)[0] if effects < songs else 0
    if count > MAX_ENTRIES or effects < songs and effects+4+8*count > songs:
        return None
    if any(struct.unpack_from('<H', image, at+effects+4+8*i)[0] >= len(instruments) for i in range(count)):
        return None
    tunes = struct.unpack_from('<I', image, at+songs)[0]
    offsets = _table(image, at+songs+4, tunes, at+samples)
    if offsets is None or offsets and (offsets[0] != songs+4+4*tunes or not _rising(offsets) or offsets[-1] >= samples):
        return None
    lowest = struct.unpack_from('<I', image, at+samples)[0] if samples+4 <= room else 0
    if lowest % 4 or not samples < lowest < room:
        return None
    starts = _table(image, at+samples, (lowest-samples)//4, at+lowest)
    if not starts:
        return None
    sounds, expected = [], starts[0]
    for start in starts:
        if start != expected or start+16 > room:
            return None
        length, loop, pitch, zero = struct.unpack_from('<4I', image, at+start)
        rate, key = pitch & 0xFFFF, pitch >> 16
        if (not 0 < length <= room-start-16 or loop != NO_LOOP and loop >= length
                or rate < 1000 or key > 127 or zero):
            return None
        sounds.append((start, length, None if loop == NO_LOOP else loop, rate, key))
        expected = (start+16+length+3) & ~3
    return dict(sections=(first, second, third, effects, songs, samples), instruments=instruments,
                effects=count, songs=offsets, samples=sounds)


def regions(image, *, check=lambda: None):
    result, at, number, tried = [], image.find(b'\x20\0\0\0'), 0, 0
    while at >= 0:
        if tried % 4096 == 0:
            check()
        tried += 1
        found = bank(image, at)
        if found is None:
            at = image.find(b'\x20\0\0\0', at+1)
            continue
        result += _describe(image, at, number, found)
        start, length, *_ = found['samples'][-1]
        number += 1
        at = image.find(b'\x20\0\0\0', at+start+16+length)
    return result


def _describe(image, at, number, found):
    first, second, third, effects, songs, samples = found['sections']
    name = f'Sound bank {number}'
    proof = f'Part of the sound bank at {at:#x}, whose sample lengths each reach exactly the next sample.'

    def part(offset, end, layout, label, kind='data', **more):
        return dict(offset=at+offset, size=end-offset, kind=kind, layout=layout, confidence='validated',
                    label=f'{name} {label}', reason=proof, **more)

    instruments, tunes, sounds = found['instruments'], found['songs'], found['samples']
    result = [part(0, instruments[0], HEADER, f'header and instrument offsets ({len(instruments)})'),
              part(instruments[0], second, INSTRUMENTS, f'instruments ({len(instruments)})')]
    if found['effects']:
        result.append(part(effects, effects+4+8*found['effects'], EFFECTS, f'sound effects ({found["effects"]})'))
    result.append(part(songs, songs+4+4*len(tunes), SONG_TABLE, f'song table ({len(tunes)} songs)'))
    for index, (start, end) in enumerate(zip(tunes, tunes[1:]+[samples])):
        result.append(part(start, end, SONG, f'song {index}', kind='music sequence'))
    result.append(part(samples, sounds[0][0], SAMPLE_TABLE, f'sample table ({len(sounds)} samples)'))
    for index, (start, length, loop, rate, key) in enumerate(sounds):
        data = at+start+16
        looped = '' if loop is None else f', loops from sample {loop}'
        result.append(part(start, start+16+length, SAMPLE, f'sample {index} (8-bit PCM, {rate} Hz{looped})',
                           kind='audio', media='audio',
                           preview_settings=dict(format='auto', source='rom', offset=at+start),
                           samples=[dict(offset=data, size=length, codec='PCM signed 8-bit', rate=rate,
                                         samples=length)]))
    return result


def preview(image, asset, selection):
    sample = asset['samples'][0]
    data = image[sample['offset']:sample['offset']+min(sample['size'], sample['rate']*30)]
    data = bytes(b ^ 0x80 for b in data)
    result = formats.preview(data, dict(format='pcm-u8', rate=sample['rate'], length=len(data)))
    result['details']['note'] = 'Signed 8-bit sample at the rate its header names, played once.'
    return result
