"""Named LZO control files and raw wave banks in bounded cartridge filesystems."""
import hashlib
import re
import struct

from .. import lzo1x
from . import audio, ptr_audio

_HEADER = b'fs\x02\x05'
_NAME = re.compile(rb'[A-Za-z0-9_./-]{1,23}')
_MAX_FILES = 4096
_MAX_FILE = 4 * 1024 * 1024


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
            if not _NAME.fullmatch(name) or raw[len(name):] != bytes(24-len(name)):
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


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    budget = [ptr_audio.MAX_FRAME_CHECKS]
    for directory in directories(image, check=check):
        for name, (start, packed, size, kind) in directory.items():
            if not name.endswith(b'.ptr') or kind != 4 or size > ptr_audio.MAX_CONTROL:
                continue
            check()
            waves = directory.get(name[:-4]+b'.wbk')
            if not waves:
                continue
            wave, wave_size, _, wave_kind = waves
            if wave_kind != 5 or image[wave:wave+16] != ptr_audio.WAVES:
                continue
            try:
                control, used = lzo1x.unpack(image[start:start+packed], limit=ptr_audio.MAX_CONTROL)
                if used != packed or len(control) != size:
                    continue
                info = ptr_audio.bank(control, 0, check=check)
            except (ValueError, audio.BankError):
                continue
            if (info['size'] != size
                    or any(s['relative_offset']+s['size'] > wave_size for s in info['samples'])
                    or not ptr_audio.fits(image, info, wave, budget, check)):
                continue
            samples = [dict(s, offset=wave+s['relative_offset']) for s in info['samples']]
            result.append(dict(
                offset=start, size=packed, label='Named libmus sample bank', kind='audio', media='audio',
                audio_kind='libmus sample bank', confidence='validated', samples=samples,
                sample_count=len(samples), table_offset=wave, table_confidence='matching named archive member',
                rate_basis='Editable preview rate; not stored in the bank',
                reason='Named archive members, decoded pointer graph, bounded wave extents and ADPCM frames agree. '
                       'The bank stores no rate; playback uses an editable preview rate.',
                compressed_control=(start, packed), control_codec='lzo1x',
                control_digest=hashlib.sha256(control).hexdigest(),
                preview_settings=dict(format='auto', source='rom', offset=start)))
    return result


def songs(image, banks, *, check=lambda: None):
    """Resolve sequences against named banks and checked shared effect banks."""
    from . import libmus_song

    by_offset = {bank['offset']: bank for bank in banks}
    result = []
    for directory in directories(image, check=check):
        for name, (start, packed, size, kind) in directory.items():
            if not name.endswith((b'.bin', b'.bfx')) or kind != 4 or size > libmus_song._MAX_BYTES:
                continue
            pair = directory.get(name[:-4]+b'.ptr')
            bank = by_offset.get(pair[0]) if pair else None
            shared = False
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
                reason=(('The paired numbered filenames and validated streams suggest a shared wave bank. '
                         if shared else 'The named archive sequence resolves to its matching validated wave bank. ')
                        + 'Playback rate is inferred.'),
                preview_settings=dict(format='auto', source='rom', offset=start)))
    return result
