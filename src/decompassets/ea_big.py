"""BIGF/BIG4 archives: a self-checking directory of named files, used by many games of one publisher.

The header is the magic, three big-endian words (data size, file count, directory size) and one row per file:
offset from the archive's start, size, NUL-terminated name. Files are padded to an alignment that the data size leaves
out, so an archive is accepted only when the directory ends exactly where its size says and the size equals the
last file's end minus the gaps between files: that rejects a magic found by chance.
"""
import re
import struct

LAYOUT = 'big-archive'
MAX_FILES = 65536
MAX_ARCHIVES = 4096
MAX_NAME = 255


def directory(image, start):
    """(extent, [(offset, size, name)]) with offsets from `start`, or None when this is not a whole archive."""
    if image[start:start+4] not in (b'BIGF', b'BIG4') or start+16 > len(image):
        return None
    size, count, header = struct.unpack_from('>3I', image, start+4)
    room = len(image)-start
    if not 0 < count <= MAX_FILES or not 16+9*count <= header <= min(size, room):
        return None
    at = start+16
    files = []
    for _ in range(count):
        if at+9 > start+header:
            return None
        offset, length = struct.unpack_from('>2I', image, at)
        end = image.find(b'\0', at+8, min(start+header, at+9+MAX_NAME))
        if end < 0 or offset < header or offset+length > room:
            return None
        files.append((offset, length, bytes(image[at+8:end]).decode('latin-1')))
        at = end+1
    if at != start+header:
        return None
    reached, gaps = header, 0
    for offset, length, _ in sorted(files):
        if offset < reached and length:
            return None
        gaps += max(0, offset-reached)
        reached = max(reached, offset+length)
    if size != reached-gaps:
        return None
    return reached, files


def regions(image, *, check=lambda: None, **kwargs):
    result = []
    found = 0
    for match in re.finditer(rb'BIG[F4]', image):
        check()
        start = match.start()
        parsed = directory(image, start)
        if not parsed:
            continue
        extent, files = parsed
        name = f'big {start:#x}'
        header = struct.unpack_from('>I', image, start+12)[0]
        result.append(dict(offset=start, size=header, kind='container', layout=LAYOUT,
                           label=f'BIG archive ({len(files):,} files)', confidence='validated',
                           archive_path=name, archive_size=extent,
                           reason='The directory ends where the header says and the files add up to the stated size.'))
        reached = header
        for index, (offset, length, label) in enumerate(sorted(files)):
            if offset > reached and not image[start+reached:start+offset].strip(b'\0'):
                result.append(dict(offset=start+reached, size=offset-reached, kind='padding', layout=LAYOUT,
                                   label='BIG archive alignment', confidence='validated',
                                   reason='Zero bytes between two files the archive directory lists.'))
            reached = max(reached, offset+length)
            if length:
                label = label or f'file {index}'
                result.append(dict(offset=start+offset, size=length, kind='archive file', layout=LAYOUT,
                                   label=f'{name}, {label}', archive_path=f'{name}/{index}-{label}',
                                   confidence='validated',
                                   reason=f'The BIG archive at {start:#x} lists this file, its start and its size.'))
        found += 1
        if found >= MAX_ARCHIVES:
            break
    return result
