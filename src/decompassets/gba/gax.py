"""The GAX sound engine's sample banks and song data, in games that carry its version string.

A sample bank is signed 8-bit PCM laid end to end, followed by a table of (address, length) word pairs that names
each sample: the table is accepted only when its samples are contiguous and the last one ends where the table starts.
Each song carries its title and composer as `"title" © name`; the block between two banks that holds those
credits is the song data.

An instrument is its waves, its envelope and a last 16 bytes: the pointers to the start of the instrument and to its
envelope, a word, and a third pointer. Instruments lie end to end, and a table with a pointer into each, in order,
follows the last.
"""
import re
import struct

from .. import formats

BANNER = b'GAX Sound Engine v'
SAMPLE, TABLE, SONGS, INSTRUMENTS = 'gax-sample', 'gax-sample-table', 'gax-songs', 'gax-instruments'
ROM_BASE = 0x08000000
MIN_SAMPLES = 8
MIN_INSTRUMENTS = 4
MAX_INSTRUMENT = 2048
MAX_PADDING = 3
MAX_TAIL = 16
MAX_BLOCK = 1024 * 1024
# The mixing rate belongs to each song, so the preview assumes a common one and says so.
RATE = 10512
CREDIT = re.compile(rb'"[ -~]{1,40}" \xa9 [ -~]{2,40}\0')


def banks(image, *, check=lambda: None):
    """[(table offset, [(offset, size)])] for every sample table."""
    words = struct.unpack_from(f'<{len(image)//4}I', image)
    top = ROM_BASE+len(image)
    found, index = [], 0
    while index+1 < len(words):
        if index % 65536 == 0:
            check()
        entries, at = [], index
        while at+1 < len(words):
            address, size = words[at], words[at+1]
            if not ROM_BASE <= address < top or not 0 < size <= top-address:
                break
            start = address-ROM_BASE
            if entries and not 0 <= start-sum(entries[-1]) <= MAX_PADDING:
                break
            entries.append((start, size))
            at += 2
        if len(entries) >= MIN_SAMPLES and 0 <= index*4-sum(entries[-1]) <= MAX_TAIL:
            found.append((index*4, entries))
            index = at
        else:
            index += 1
    return found


def instruments(image, *, check=lambda: None):
    """[(start, end of the pointer table, count)] for every set of instruments."""
    words = struct.unpack_from(f'<{len(image)//4}I', image)
    found, first, reached, count = [], 0, None, 0

    def close():
        if count >= MIN_INSTRUMENTS and reached//4+count <= len(words):
            table = [w-ROM_BASE for w in words[reached//4:reached//4+count]]
            if all(a <= at < b for at, (a, b) in zip(table, spans)):
                found.append((first, reached+4*count, count))

    spans = []
    for index in range(len(words)-3):
        if index % 65536 == 0:
            check()
        start, at = words[index]-ROM_BASE, index*4
        if not 0 < at-start <= MAX_INSTRUMENT or start % 4:
            continue
        envelope, last = words[index+1]-ROM_BASE, words[index+3]-ROM_BASE
        if not start < envelope < last < at:
            continue
        if start != reached:
            close()
            first, count, spans = start, 0, []
        reached, count = at+16, count+1
        spans.append((start, reached))
    close()
    return found


def regions(image, *, check=lambda: None):
    if image.find(BANNER) < 0:
        return []
    result, found = [], banks(image, check=check)
    for number, (table, entries) in enumerate(found):
        for index, (offset, size) in enumerate(entries):
            result.append(dict(offset=offset, size=size, kind='audio', layout=SAMPLE, confidence='validated',
                               label=f'GAX bank {number}, sample {index} (8-bit PCM)',
                               preview_settings=dict(format='auto', source='rom', offset=offset),
                               media='audio', rate_basis='assumed',
                               samples=[dict(offset=offset, size=size, codec='PCM signed 8-bit', rate=RATE,
                                             samples=size)],
                               reason=f'The sample table at {table:#x} gives its start and length.'))
        result.append(dict(offset=table, size=len(entries)*8, kind='data', layout=TABLE, confidence='validated',
                           label=f'GAX bank {number} sample table ({len(entries)} samples)',
                           reason='Addresses and lengths of samples that lie end to end before it.'))
    for start, end, count in instruments(image, check=check):
        result.append(dict(offset=start, size=end-start, kind='data', layout=INSTRUMENTS, confidence='validated',
                           label=f'GAX instruments ({count})',
                           reason=f'{count} instruments end to end, each with pointers to its own parts, then a table '
                                  'with a pointer into each.'))
    for (table, entries), (_, following) in zip(found, found[1:]):
        start, end = table+len(entries)*8, following[0][0]
        if 0 < end-start <= MAX_BLOCK and (credits := CREDIT.findall(image, start, end)):
            names = ', '.join(c[:-1].decode('latin-1').split(' \xa9 ')[0] for c in credits[:6])
            result.append(dict(offset=start, size=end-start, kind='music sequence', layout=SONGS,
                               confidence='tentative', label=f'GAX song data ({len(credits)} credited songs)',
                               reason=f'Between two GAX sample banks, with the song credits {names}. '
                                      'Songs, instruments and effects are not yet split.'))
    return result


def preview(image, asset, selection):
    data = bytes(b ^ 0x80 for b in image[asset['offset']:asset['offset']+min(asset['size'], RATE*30)])
    result = formats.preview(data, dict(format='pcm-u8', rate=selection.get('rate') or RATE, length=len(data)))
    result['details']['note'] = 'Signed 8-bit sample. The playback rate is assumed: each GAX song sets its own.'
    return result
