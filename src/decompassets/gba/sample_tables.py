"""Sound samples listed in a table of 16-byte records, as some games' own sound code keeps them.

Two tables are read. One gives each sample's address, length in bytes and a loop flag, the samples lying end to end:
that proves every sample's extent. The other gives an address and a length in frames of a fixed number of bytes; the
frame length is worked out from the gaps between the addresses, so those samples are only likely.
"""
from __future__ import annotations

import math
import re
import struct
from statistics import median

from .. import formats

ROM = 0x08000000
SAMPLE, TABLE = 'gba-table-sample', 'gba-sample-table'
RECORD = 16
MIN_SIZED, MIN_FRAMED = 8, 16
MAX_SAMPLE = 1 << 22
FRAMES = (32, 2048)  # bytes a frame of the frame-counted table may be
RATE = 11025


def _smooth(data):
    """Whether signed 8-bit samples change less from one to the next than between distant ones, as sound does."""
    sample = data[:4096]
    if len(sample) < 64:
        return False
    values = [(b+128 & 255)-128 for b in sample]
    near = sum(abs(a-b) for a, b in zip(values, values[1:]))
    far = sum(abs(a-b) for a, b in zip(values, values[len(values)//3:]))
    return near/(len(values)-1) < 0.8*far/(len(values)-len(values)//3)


def _records(image, check):
    """{offset: (address as an image offset, second, third, fourth word)} of every word that could begin a record."""
    found = {}
    for n, match in enumerate(re.finditer(rb'[\x08\x09]', image[3::4])):
        if n % 65536 == 0:
            check()
        at = 4*match.start()
        if at+RECORD > len(image):
            break
        pointer, second, third, fourth = struct.unpack_from('<4I', image, at)
        start = pointer-ROM
        if 0 <= start < len(image):
            found[at] = (start, second, third, fourth)
    return found


def _runs(records, ok, follows):
    """Each longest run of adjacent records that `ok` accepts and that `follows` one another."""
    done = set()
    for at in sorted(records):
        if at in done or not ok(records[at]):
            continue
        run = [at]
        while (nxt := run[-1]+RECORD) in records and ok(records[nxt]) and follows(records[run[-1]], records[nxt]):
            run.append(nxt)
        done.update(run)
        yield run


def _sample(start, size, confidence, label, reason):
    return dict(offset=start, size=size, kind='audio', layout=SAMPLE, confidence=confidence, label=label,
                preview_settings=dict(format='auto', source='rom', offset=start), media='audio', rate_basis='assumed',
                samples=[dict(offset=start, size=size, codec='PCM signed 8-bit', rate=RATE, samples=size)],
                reason=reason)


def _table(start, count, label, reason):
    return dict(offset=start, size=count*RECORD, kind='data', layout=TABLE, confidence='validated',
                label=f'{label} ({count} samples)', reason=reason)


def regions(image, *, check=lambda: None):
    records = _records(image, check)
    result, covered = [], set()

    def sized(r):
        return 16 <= r[1] <= MAX_SAMPLE and r[2] in (0, 1) and not r[3] and r[0]+r[1] <= len(image)

    for run in _runs(records, sized, lambda a, b: a[0]+a[1] == b[0]):
        entries = [records[at] for at in run]
        if len(run) < MIN_SIZED or sum(_smooth(image[s:s+n]) for s, n, *_ in entries) < len(run)//2:
            continue
        table = run[0]
        for n, (start, size, *_) in enumerate(entries):
            result.append(_sample(start, size, 'validated', f'Sound sample {n} of the table at {table:#x} (8-bit PCM)',
                                  f'The table at {table:#x} gives its start and length, and the samples lie end to '
                                  'end.'))
            covered.add(start)
        result.append(_table(table, len(run), 'Sound sample table', 'Addresses and lengths of samples end to end.'))

    def framed(r):
        return 0 < r[1] <= MAX_SAMPLE and not r[2] and 0 < r[3] <= 0x100

    for run in _runs(records, framed, lambda a, b: a[3] == b[3]):
        if len(run) < MIN_FRAMED:
            continue
        counts = {records[at][0]: records[at][1] for at in run}
        starts = sorted(counts)
        ratios = [(b-a)/counts[a] for a, b in zip(starts, starts[1:])]
        if len(ratios) < MIN_FRAMED-1:
            continue
        frame = median(ratios)
        if not FRAMES[0] <= frame <= FRAMES[1] or sum(abs(r-frame) <= frame/10 for r in ratios) < 0.8*len(ratios):
            continue
        sizes = {}
        for start, after in zip(starts, starts[1:]+[len(image)]):
            sizes[start] = min(after-start, math.ceil(counts[start]*frame*1.1))
        sizes[starts[-1]] = min(round(counts[starts[-1]]*frame), len(image)-starts[-1])
        if sum(_smooth(image[s:s+n]) for s, n in sizes.items()) < len(sizes)//2:
            continue
        table = run[0]
        for start, size in sizes.items():
            if start not in covered:
                result.append(_sample(
                    start, size, 'tentative', f'Sound sample from the table at {table:#x} (8-bit PCM)',
                    f'The table at {table:#x} lists it with {counts[start]} frames; across the table a frame is about '
                    f'{frame:.0f} bytes.'))
        result.append(_table(table, len(run), 'Sound frame table', 'Addresses and frame counts of samples.'))
    return result


def preview(image, asset, selection):
    data = bytes(b ^ 0x80 for b in image[asset['offset']:asset['offset']+min(asset['size'], RATE*30)])
    result = formats.preview(data, dict(format='pcm-u8', rate=selection.get('rate') or RATE, length=len(data)))
    result['details']['note'] = 'Signed 8-bit sample. The playback rate is assumed.'
    return result
