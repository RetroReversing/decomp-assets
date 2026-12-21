"""Sequential sized-file archives: their independently checked B1 audio controls and the files they name."""
import re
import struct

from .. import rnc
from ..formats import AssetError
from . import audio, dean_codec

_ANCHOR = re.compile(rb'(?:~audio~|audio)[\\/]music\.ctl\x00', re.I)
_NAME = re.compile(rb'[!-~]{1,120}\x00')
_PREFIXES = (b'~audio~/', b'audio/')
_MAX_DIRECTORY = 128 * 1024
_MAX_FILES = 1024


def _directory(image, start, anchor):
    cursor = start
    entries = []
    for _ in range(_MAX_FILES):
        if cursor + 4 > len(image):
            return None
        size = int.from_bytes(image[cursor:cursor + 4], 'big')
        if size == 0xffffffff:
            cursor += 4
            break
        if not 0 < size <= len(image):
            return None
        name = _NAME.match(image, cursor + 4, min(len(image), cursor + 125))
        if name is None:
            return None
        entries.append((name[0][:-1].lower().replace(b'\\', b'/'), size))
        cursor = name.end()
        if cursor > anchor + _MAX_DIRECTORY:
            return None
    else:
        return None
    if len(entries) < 4:
        return None
    if (entries[0][0] == b'bin/frontend.bin' and image[cursor:cursor+4] != b'RNC\x01'
            and image[(cursor+3)&~3:((cursor+3)&~3)+4] == b'RNC\x01'):
        return None  # The checksum-checked frontend reader handles padded payloads.
    names = [name for name, _ in entries]
    if len(set(names)) < len(names):
        return None
    control = next((prefix + b'music.ctl' for prefix in _PREFIXES
                    if prefix + b'music.ctl' in names and prefix + b'music.tbl' in names), None)
    if control is None:
        return None
    # A 2-D party game pads its directory with two bytes after the terminator, and its files begin on the next word:
    # where the files begin is where the control's own header is found.
    for payload in dict.fromkeys((cursor, (cursor + 3) & ~3)):
        spans, at = {}, payload
        for name, size in entries:
            spans[name] = (at, at + size)
            at += size
        if at <= len(image) and _control_header(image, *spans[control]):
            return len(entries), spans, payload
    if (cursor + sum(size for _, size in entries)) > len(image):
        return None
    spans, at = {}, cursor
    for name, size in entries:
        spans[name] = (at, at + size)
        at += size
    return len(entries), spans, cursor


def _control_header(image, start, end):
    """The sized archive's control: a count of two banks, then each bank's relocation with a zero word between."""
    if end - start < 20:
        return False
    count, first, zero, second, _ = struct.unpack_from('>5I', image, start)
    return count == 2 and not zero and 20 <= first <= second


def directories(image, *, check=lambda: None, listed=False):
    """Each directory's members as {name: (start, end)}; with `listed`, (directory offset, first member, members)
    for the directories this module reads itself, which name every member, and None for the frontend ones."""
    seen = set()
    for hit in _ANCHOR.finditer(image):
        check()
        candidates = []
        for start in range(max(0, hit.start() - _MAX_DIRECTORY + 3) & ~3, hit.start(), 4):
            if image[start + 4:start + 5] not in b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_~':
                continue
            parsed = _directory(image, start, hit.start())
            if parsed:
                candidates.append((start, *parsed))
        if candidates:
            # Suffixes of a valid directory also parse. The longest includes its
            # prefix; independent equal-length candidates remain ambiguous.
            candidates.sort(key=lambda row: row[1], reverse=True)
            if len(candidates) == 1 or candidates[0][1] > candidates[1][1]:
                start, _, directory, payload = candidates[0]
                seen.update(directory[prefix + b'music.ctl'] for prefix in _PREFIXES
                            if prefix + b'music.ctl' in directory)
                yield (start, payload, directory) if listed else directory
    # Frontend archives may pad their directory before the first member. The
    # archive reader checks both program output checksums before exposing it.
    from . import iguana_archive

    for directory in iguana_archive.directories(image, check=check):
        control = directory.get(b'audio/music.ctl')
        if control and b'audio/music.tbl' in directory and control not in seen:
            seen.add(control)
            yield (None, None, directory) if listed else directory


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    codebooks = dean_codec.table_offset(image)
    for listing, payload, directory in directories(image, check=check, listed=True):
        banks = len(result)
        prefix = next((p for p in _PREFIXES if p + b'music.ctl' in directory and p + b'music.tbl' in directory), None)
        if prefix is None:
            continue
        start, end = directory[prefix + b'music.ctl']
        wave, wave_end = directory[prefix + b'music.tbl']
        if end - start < 20 or int.from_bytes(image[start:start + 4], 'big') != 2:
            continue
        _, first, zero, second, _ = struct.unpack_from('>5I', image, start)
        middle = second - first + 20
        if zero or first < 20 or not 28 <= middle < end - start or middle % 4:
            continue
        for offset, relocation, limit in ((start + 20, first, start + middle),
                                          (start + middle, second, end)):
            try:
                bank = audio.bank(image, offset, relocation_base=relocation, control_end=limit,
                                  sample_only=True, partial_samples=True, dean_codebooks=codebooks, check=check)
            except audio.BankError:
                continue
            bank['corroborated'] = True
            if (any(relative + size > wave_end - wave for relative, size in bank['extents'])
                    or not audio._fits(image, bank, wave, [audio.MAX_HEADER_CHECKS], check)):
                continue
            samples = []
            for sample in bank['samples']:
                check()
                sample = dict(sample, offset=wave + sample['relative_offset'])
                if sample['codec'] == 'Acclaim DEAN':
                    try:
                        dean_codec.decode(image, codebooks, image[sample['offset']:sample['offset']+sample['size']], 1)
                    except AssetError:
                        continue
                samples.append(sample)
            if not samples:
                continue
            result.append(dict(offset=offset, size=bank['size'], label='Archive audio samples', kind='audio',
                               media='audio', audio_kind='sample bank', confidence='validated', samples=samples,
                               table_offset=wave, table_confidence='validated',
                               reason='Named archive members, relocated control pointers, bounded sample extents and codec checks agree. Playback uses the bank rate; game pitch may differ.',
                               preview_settings=dict(format='auto', source='rom', offset=offset)))
        if listing is not None and len(result) > banks:
            result.extend(_members(image, listing, payload, directory, check))
    return result


def _members(image, listing, payload, directory, check):
    """The directory and each file it names, once its audio bank has proved where the files begin.

    A 2-D party game keeps 15 MB this way: its music, sound effects, a picture and 41 screens packed as chunked RNC
    streams (method byte 0x81), whose first chunk is decoded to check it."""
    found = [dict(offset=listing, size=payload-listing, kind='pointer table', media='metadata', confidence='validated',
                  label='Sized file directory', files=len(directory),
                  reason=f'{len(directory)} names, each after its file\'s size; the files follow it back to back and '
                         'its audio control and samples are where the sizes put them.')]
    for name, (start, end) in directory.items():
        check()
        if end <= start:
            continue
        label = name.decode('ascii', 'replace')
        row = dict(offset=start, size=end-start, label=label, archive_path=label, confidence='validated',
                   kind='data', member_storage='stored',
                   reason=f'Listed in the sized file directory at {listing:#x}: {end-start:,} bytes.')
        if (layout := _chunked(image, start, end, check)) is not None:
            row.update(kind='compressed', expanded_size=layout['size'], member_storage='chunked RNC',
                       reason=row['reason'][:-1] + f', a chunked RNC stream of {layout["size"]:,} bytes '
                                                   'whose first chunk decodes.')
        found.append(row)
    return found


def _chunked(image, start, end, check):
    """The layout of a chunked RNC stream that fills this member, or None."""
    layout = rnc.checked_chunked(image[:end], start, check=check)
    return layout if layout and start + layout['extent'] <= end else None
