"""Files listed as (start, end) cartridge offsets, the start's top bit marking a compressed one.

A compressed file opens with its own stored size in one word, which proves the flag and the extent. Seen in a 12 MB
cartridge whose 2 MB of compressed screens and data sit behind one such table.
"""

import re
import struct

LAYOUT = 'flagged-file-table'
_FILE = 'flagged-table-file'
_MINIMUM = 16
# A compressed start: the flag, then a cartridge offset below 64 MiB.
_HIT = re.compile(rb'[\x80-\x83]...', re.S)


def _files(image, at):
    """The back-to-back files listed from `at`, as (start, end, compressed)."""
    files = []
    while at + 8 <= len(image):
        first, end = struct.unpack_from('>II', image, at)
        start, packed = first & 0x7fffffff, first >> 31
        if not (0x1000 <= start < end <= len(image) and (not files or start == files[-1][1])):
            break
        # The stored size word, less the byte that aligns the next file.
        if packed and not 0 <= end - start - int.from_bytes(image[start:start + 4], 'big') <= 1:
            break
        files.append((start, end, packed))
        at += 8
    return files


def regions(image, *, check=lambda: None, progress=lambda _: None, **kwargs):
    result, skip = [], 0
    for index, hit in enumerate(_HIT.finditer(image)):
        at = hit.start()
        if not index % 4096:
            check()
        if at % 4 or at < skip:
            continue
        files = _files(image, at)
        if len(files) < _MINIMUM or not sum(packed for _, _, packed in files):
            continue
        skip = at + 8 * len(files)
        result.append(dict(offset=at, size=8 * len(files), kind='data', layout=LAYOUT, confidence='validated',
                           label=f'File table ({len(files):,} files)',
                           reason='Pairs of cartridge offsets that place files back to back.'))
        for number, (start, end, packed) in enumerate(files):
            result.append(dict(offset=start, size=end - start, kind='compressed' if packed else 'archive file',
                               layout=_FILE, confidence='validated', archive_path=f'file table {at:#x}/{number}',
                               label=f'Compressed file {number}' if packed else f'File {number}',
                               reason=('Its first word is the size the file table gives it; the unpacking format '
                                       'is not decoded.') if packed else 'The file table places this file.'))
    return result
