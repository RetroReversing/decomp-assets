"""Named LZO control files and raw wave banks in bounded cartridge filesystems."""
import hashlib
import itertools
import re
import struct

from .. import lzo1x
from . import audio, ptr_audio

_HEADER = b'fs\x02\x05'
_NAME = re.compile(rb'[A-Za-z0-9_./-]{1,23}')
_MAX_FILES = 4096
_MAX_FILE = 4 * 1024 * 1024
_MAX_RAW_FILE = 16 * 1024 * 1024


def directories(image, *, check=lambda: None):
    for hit in re.finditer(re.escape(_HEADER), image):
        check()
        base = hit.start()
        if base % 8 or base+16 > len(image):
            continue
        reserved, table, count = struct.unpack_from('>3I', image, base+4)
        if (reserved or not 4 <= count <= _MAX_FILES or table < 16 or table % 8
                or base+table+count*40 > len(image)):
            continue
        files = {}
        previous = 16
        for i in range(count):
            if i % 64 == 0:
                check()
            at = base+table+i*40
            raw = bytes(image[at:at+24])
            name = raw.split(b'\0', 1)[0]
            # The filename is NUL-terminated; some directory writers leave
            # bytes from previous names or source paths after that terminator.
            if not _NAME.fullmatch(name) or b'\0' not in raw:
                break
            name = name.lower()
            unpacked, offset, kind, packed = struct.unpack_from('>4I', image, at+24)
            if (name in files or kind not in (4, 5) or not 0 < packed <= _MAX_FILE
                    or not 0 < unpacked <= _MAX_FILE or offset % 8 or offset < previous
                    or offset-previous > 7 or offset+packed > table
                    or kind == 5 and packed != unpacked):
                break
            files[name] = (base+offset, packed, unpacked, kind)
            previous = offset+packed
        else:
            if table-previous <= 7:
                yield files
    yield from _legacy_directories(image, check)


def _legacy_directories(image, check):
    """Read the earlier directory with an inline table and 32-byte names."""
    first_name = re.compile(rb'(?<![A-Za-z0-9_./-])[A-Za-z0-9_./-]{1,27}\.wms\0')
    for match in first_name.finditer(image):
        check()
        base = match.start()-16
        if base < 0 or base % 8:
            continue
        table_size, repeated, count, _ = struct.unpack_from('>4I', image, base)
        if (not 8 <= count <= _MAX_FILES or table_size != repeated or table_size != 16+count*48
                or base+table_size > len(image)):
            continue
        files = {}
        previous = table_size
        for i in range(count):
            if i % 64 == 0:
                check()
            at = base+16+i*48
            raw = bytes(image[at:at+32])
            name = raw.split(b'\0', 1)[0]
            if not re.fullmatch(rb'[A-Za-z0-9_./-]{1,31}', name) or b'\0' not in raw:
                break
            name = name.lower()
            unpacked, offset, kind, packed = struct.unpack_from('>4I', image, at+32)
            limit = _MAX_RAW_FILE if kind == 5 else _MAX_FILE
            if (name in files or kind not in (4, 5) or not 0 < packed <= limit
                    or not 0 < unpacked <= limit or offset % 8 or offset < previous
                    or offset-previous > 7 or base+offset+packed > len(image)
                    or kind == 5 and packed != unpacked):
                break
            files[name] = (base+offset, packed, unpacked, kind)
            previous = offset+packed
        else:
            yield files


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    budget = [ptr_audio.MAX_FRAME_CHECKS]
    for directory in directories(image, check=check):
        for name, (start, packed, size, kind) in directory.items():
            if not name.endswith(b'.ptr') or kind not in (4, 5) or size > ptr_audio.MAX_CONTROL:
                continue
            check()
            waves = directory.get(name[:-4]+b'.wbk')
            if not waves:
                continue
            wave, wave_size, _, wave_kind = waves
            if wave_kind != 5 or image[wave:wave+16] != ptr_audio.WAVES:
                continue
            try:
                if kind == 4:
                    control, used = lzo1x.unpack(image[start:start+packed], limit=ptr_audio.MAX_CONTROL)
                    if used != packed or len(control) != size:
                        continue
                    info = ptr_audio.bank(control, 0, check=check)
                else:
                    info = ptr_audio.bank(image, start, check=check)
            except (ValueError, audio.BankError):
                continue
            if (info['size'] != size
                    or any(s['relative_offset']+s['size'] > wave_size for s in info['samples'])
                    or not ptr_audio.fits(image, info, wave, budget, check)):
                continue
            samples = [dict(s, offset=wave+s['relative_offset']) for s in info['samples']]
            asset = dict(
                offset=start, size=packed, label='Named libmus sample bank', kind='audio', media='audio',
                audio_kind='libmus sample bank', confidence='validated', samples=samples,
                sample_count=len(samples), table_offset=wave, table_confidence='matching named archive member',
                rate_basis='Editable preview rate; not stored in the bank',
                reason='Named archive members, decoded pointer graph, bounded wave extents and ADPCM frames agree. '
                       'The bank stores no rate; playback uses an editable preview rate.',
                preview_settings=dict(format='auto', source='rom', offset=start))
            if kind == 4:
                asset.update(compressed_control=(start, packed), control_codec='lzo1x',
                             control_digest=hashlib.sha256(control).hexdigest())
            result.append(asset)
    return result


def _song_banks(image, directory, banks, check):
    """Infer song-bank links from repeated pointer rows and matching ROM strings."""
    songs = {name[:-4] for name in directory if name.endswith(b'.bin')
             and name[:-4]+b'.ptr' not in directory}
    bank_names = {name[:-4] for name, entry in directory.items()
                  if name.endswith(b'.ptr') and entry[0] in banks}
    if not songs or len(songs) > 128 or len(bank_names) > 128:
        return {}
    positions = {}
    for name in songs | bank_names:
        check()
        pattern = re.escape(name+b'\0')
        positions[name] = list(itertools.islice((m.start() for m in re.finditer(pattern, image)
                              if m.start() % 4 == 0 and (not m.start() or image[m.start()-1] == 0)), 8))
    differences = {}
    for song in songs:
        for bank in bank_names:
            for a in positions[song]:
                for b in positions[bank]:
                    differences.setdefault(b-a, []).append((song, bank, a))
    rows = {}
    for match in re.finditer(rb'([\x80\x81]...)\1\1', image, re.DOTALL):
        at = match.start()-4
        if at < 0 or at % 4:
            continue
        first, second = struct.unpack_from('>II', image, at)
        if not 0x80000000 <= first < 0x80800000 or not 0x80000000 <= second < 0x80800000:
            continue
        for song, bank, offset in differences.get(second-first, ()):
            rows.setdefault(offset-(first & 0xffffff), []).append((at, song, bank))
    matches = {}
    for candidates in rows.values():
        candidates.sort()
        runs = []
        for row in candidates:
            if runs and row[0] == runs[-1][-1][0]+16:
                runs[-1].append(row)
            else:
                runs.append([row])
        for run in runs:
            if len(run) >= 4 and len({row[2] for row in run}) >= 2:
                for _, song, bank in run:
                    matches.setdefault(song, set()).add(bank)
    return {song: next(iter(names)) for song, names in matches.items() if len(names) == 1}


def _legacy_songs(image, directory, banks, check):
    """Tie raw songs to raw banks through repeated named pointer records."""
    from . import libmus_song

    songs = {name[:-4] for name, entry in directory.items() if name.endswith(b'.bin') and entry[3] == 5}
    names = {name[:-4] for name, entry in directory.items()
             if name.endswith(b'.ptr') and entry[3] == 5 and entry[0] in banks}
    if not songs or len(songs) > 128 or len(names) > 128:
        return []
    positions = {}
    for name in songs | names:
        check()
        positions[name] = list(itertools.islice((m.start() for m in re.finditer(re.escape(name+b'\0'), image)
                              if m.start() % 4 == 0 and (not m.start() or image[m.start()-1] == 0)), 8))
    differences = {}
    for song in songs:
        for bank in names:
            for a in positions[bank]:
                for b in positions[song]:
                    differences.setdefault(b-a, []).append((song, bank, a))
    rows = {}
    for match in re.finditer(rb'[\x80\x81]...[\x80\x81]...\0\0\0\x08', image, re.DOTALL):
        at = match.start()
        if at < 4 or at % 4:
            continue
        bank_ptr, song_ptr = struct.unpack_from('>2I', image, at)
        label_ptr = int.from_bytes(image[at-4:at], 'big')
        if any(not 0x80000000 <= ptr < 0x80800000 for ptr in (bank_ptr, song_ptr, label_ptr)):
            continue
        for song, bank, offset in differences.get(song_ptr-bank_ptr, ()):
            base = offset-(bank_ptr & 0xffffff)
            label = base+(label_ptr & 0xffffff)
            if (not 0 <= label < len(image) or label % 4
                    or not re.match(rb'[A-Za-z0-9_./-]{1,23}\0', image[label:label+24])):
                continue
            rows.setdefault((base, bank), []).append((at, song))
    matches = {}
    for (_, bank), entries in rows.items():
        if len({song for _, song in entries}) < 4 or max(at for at, _ in entries)-min(at for at, _ in entries) > 0x1000:
            continue
        for _, song in entries:
            matches.setdefault(song, set()).add(bank)
    result = []
    for song, candidates in sorted(matches.items()):
        if len(candidates) != 1:
            continue
        bank_name = next(iter(candidates))
        start, size, _, _ = directory[song+b'.bin']
        bank = banks[directory[bank_name+b'.ptr'][0]]
        raw = image[start:start+size]
        score = libmus_song.song(raw, {sample['instrument'] for sample in bank['samples']},
                                allow_single=True, allow_auxiliary=True)
        if score is None:
            continue
        result.append(dict(offset=start, size=size, kind='music sequence', media='audio',
            audio_kind='indexed sample directory', control=bank['offset'], table_offset=bank['table_offset'],
            sequence_digest=hashlib.sha256(raw).hexdigest(), allow_single=True, allow_auxiliary=True,
            layout='libmus-raw-song',
            confidence='validated', label='Named libmus song', channels=score['channels'],
            notes=len(score['notes']), loops=score['loops'],
            samples=[dict(offset=start, size=size, codec='Nintendo libmus', label='Song', preview_available=True)],
            reason='Named pointer records and the validated tracks suggest this wave bank. '
                   'Auxiliary bytes are not interpreted and playback rate is inferred.',
            preview_settings=dict(format='auto', source='rom', offset=start)))
    return result


def songs(image, banks, *, check=lambda: None):
    """Resolve sequences against named banks and checked shared effect banks."""
    from . import libmus_song

    by_offset = {bank['offset']: bank for bank in banks}
    result = []
    for directory in directories(image, check=check):
        song_banks = _song_banks(image, directory, by_offset, check)
        result.extend(_legacy_songs(image, directory, by_offset, check))
        for name, (start, packed, size, kind) in directory.items():
            if not name.endswith((b'.bin', b'.bfx')) or kind != 4 or size > libmus_song._MAX_BYTES:
                continue
            pair = directory.get(name[:-4]+b'.ptr')
            bank = by_offset.get(pair[0]) if pair else None
            shared = False
            table = False
            if bank is None and name.endswith(b'.bin') and name[:-4] in song_banks:
                bank = by_offset[directory[song_banks[name[:-4]]+b'.ptr'][0]]
                table = True
            if bank is None and name.endswith(b'.bfx') and name[-5:-4].isdigit():
                prefix, digit = name[:-5], name[-5:-4]
                candidates = []
                for sibling in b'0123456789':
                    other = bytes([sibling])
                    if other == digit:
                        continue
                    other_entry = directory.get(prefix+other+b'.bfx')
                    shared_pair = directory.get(prefix+min(digit, other)+max(digit, other)+b'.ptr')
                    candidate = by_offset.get(shared_pair[0]) if shared_pair else None
                    if not other_entry or candidate is None or other_entry[3] != 4:
                        continue
                    p, n, length, _ = other_entry
                    if length > libmus_song._MAX_BYTES:
                        continue
                    try:
                        data, used = lzo1x.unpack(image[p:p+n], limit=length)
                    except ValueError:
                        continue
                    waves = {sample['instrument'] for sample in candidate['samples']}
                    if used == n and len(data) == length and libmus_song.binary_effects(data, waves, allow_empty=True):
                        candidates.append(candidate)
                if len(candidates) == 1:
                    bank, shared = candidates[0], True
            if bank is None:
                continue
            check()
            try:
                raw, used = lzo1x.unpack(image[start:start+packed], limit=size)
            except ValueError:
                continue
            if used != packed or len(raw) != size:
                continue
            waves = {sample['instrument'] for sample in bank['samples']}
            effects = name.endswith(b'.bfx')
            if effects:
                scores = libmus_song.binary_effects(raw, waves, allow_empty=True)
                if not scores:
                    continue
                indices = [i for i, score in enumerate(scores) if score['notes']]
            else:
                score = libmus_song.binary_song(raw, waves)
                if score is None or score['extent'] != size:
                    continue
                scores, indices = [score], [0]
            result.append(dict(offset=start, size=packed, kind='audio sequence' if effects else 'music sequence', media='audio',
                audio_kind='indexed sample directory', control=bank['offset'],
                compressed_control=bank['compressed_control'], control_codec='lzo1x',
                control_digest=bank['control_digest'], table_offset=bank['table_offset'],
                sequence_codec='lzo1x', sequence_size=size,
                sequence_digest=hashlib.sha256(raw).hexdigest(),
                layout='libmus-binary-effects' if effects else 'libmus-binary-song',
                confidence='validated', label='Named libmus effects' if effects else 'Named libmus song',
                channels=max(s['channels'] for s in scores),
                notes=sum(len(s['notes']) for s in scores), loops=sum(s['loops'] for s in scores),
                allow_empty=effects, sequence_indices=indices,
                samples=[dict(offset=start, size=packed, codec='Nintendo libmus',
                              label=f'Effect {i+1}' if effects else 'Song', preview_available=True)
                         for i in indices],
                reason=(('A repeated ROM pointer table and validated streams suggest this wave bank. '
                         if table else 'The paired numbered filenames and validated streams suggest a shared wave bank. '
                         if shared else 'The named archive sequence resolves to its matching validated wave bank. ')
                        + 'Playback rate is inferred.'),
                preview_settings=dict(format='auto', source='rom', offset=start)))
    return result
