"""Runtime-linked RNC music directories and instrument banks."""
import struct

from . import compact_midi, textures

LAYOUT = 'runtime-rnc-indexed-music'


def score_rows(data, *, check=lambda: None):
    """Validate an indexed child containing complete compact MIDI sequences."""
    outer = textures._blocks(data, 0, len(data))
    if outer is None or len(outer) != 2:
        return None
    children = textures._blocks(data, *outer[1])
    if children is None or not 2 <= len(children) <= 128:
        return None
    rows, event_count = [], 0
    for lo, hi in children:
        check()
        score = compact_midi.sequence(data[lo:hi])
        if score is None:
            return None
        division, events = score
        event_count += len(events)
        if event_count > 262144:
            return None
        notes = sum(event.status & 0xf0 == 0x90 and event.duration > 0 and event.data[1] > 0 for event in events)
        rows.append(dict(offset=lo, size=hi-lo, division=division, notes=notes))
    return rows if any(row['notes'] for row in rows) else None


def queue_link(ram, sequence_addresses, bank_address, *, check=lambda: None):
    """Require consecutive libaudio bank/sequence events in one linked queue."""
    if not 0 <= bank_address <= 0x7fffff:
        return False
    for at in range(0, len(ram)-20, 4):
        if not at % 0x10000:
            check()
        nxt, previous, _, event = struct.unpack_from('>IIII', ram, at)
        if event >> 16 != 14 or struct.unpack_from('>I', ram, at+16)[0] != 0x80000000+bank_address:
            continue
        if nxt >> 24 != 0x80 or previous >> 24 != 0x80:
            continue
        prior = previous & 0xffffff
        if prior+4 > len(ram) or struct.unpack_from('>I', ram, prior)[0] != 0x80000000+at:
            continue
        node = nxt & 0xffffff
        if node+20 > len(ram):
            continue
        _, back, _, event, target = struct.unpack_from('>IIIII', ram, node)
        if back != 0x80000000+at or event >> 16 != 13 or target >> 24 != 0x80:
            continue
        seq = target & 0xffffff
        if seq+4 <= len(ram) and struct.unpack_from('>I', ram, seq)[0] in sequence_addresses:
            return True
    return False


def _bank_capture(ram, controls, bank, *, check=lambda: None):
    """Find a relocated bank and its one consistently relocated cartridge table."""

    if len(controls) < 1152 or len(bank['samples']) < 8:
        return []
    bank_offset = struct.unpack_from('>I', controls, 4)[0]
    if bank_offset >= len(controls):
        return []
    records = []
    for sample in bank['samples']:
        needle = struct.pack('>II', sample['relative_offset'], sample['size'])
        first = controls.find(needle)
        if first < 0 or first % 4 or controls.find(needle, first+1) >= 0:
            return []
        records.append((first, sample['relative_offset']))
    results, visits = [], 0
    for offset in range(1024, min(len(controls)-64, 5120), 256):
        signature = controls[offset:offset+64]
        if len(set(signature)) < 8:
            continue
        pos = ram.find(signature)
        while pos >= 0:
            visits += 1
            if visits > 1024:
                return []
            check()
            base = pos-offset
            if 0 <= base and base+len(controls) <= len(ram):
                bases = set()
                for record, relative in records:
                    pointer = struct.unpack_from('>I', ram, base+record)[0]
                    if pointer >> 28 != 0xb or (pointer & 0x0fffffff) < relative:
                        break
                    bases.add((pointer & 0x0fffffff)-relative)
                else:
                    if len(bases) == 1:
                        results.append((base+bank_offset, bases.pop()))
            pos = ram.find(signature, pos+1)
            if len(results) > 16:
                return []
        if results:
            break
    return list(set(results))


def player_link(ram, sequence_ranges, controls, *, check=lambda: None):
    """Find a relocated instrument bank and a player pointing into a captured score."""
    if len(controls) < 12:
        return False
    bank = struct.unpack_from('>I', controls, 4)[0]
    if bank + 12 > len(controls):
        return False
    count = struct.unpack_from('>H', controls, bank)[0]
    if not 2 <= count <= 128 or bank + 12 + 4*count > len(controls):
        return False
    offsets = struct.unpack_from(f'>{count}I', controls, bank+12)
    if any(not 0 < value < len(controls) for value in offsets):
        return False
    signature = controls[bank:bank+2] + b'\x01\x00' + controls[bank+4:bank+12]
    at = ram.find(signature)
    visits = 0
    while at >= 0:
        check()
        visits += 1
        if visits > 1024:
            return False
        base = at-bank
        if base >= 0 and at+12+4*count <= len(ram):
            actual = struct.unpack_from(f'>{count}I', ram, at+12)
            if all(pointer == 0x80000000+base+offset for pointer, offset in zip(actual, offsets)):
                pointer = struct.pack('>I', 0x80000000+at)
                player = ram.find(pointer)
                while player >= 0:
                    visits += 1
                    if visits > 1024:
                        return False
                    if player % 4 == 0 and player+36+16*4 <= len(ram):
                        seq = struct.unpack_from('>I', ram, player+12)[0]
                        for start, end in sequence_ranges:
                            if seq == start:
                                tracks = struct.unpack_from('>16I', ram, player+36)
                                if sum(start <= value < end for value in tracks) >= 2:
                                    return True
                    player = ram.find(pointer, player+1)
        at = ram.find(signature, at+1)
    return False


def _chunked_score(image, start, *, check=lambda: None):
    from .. import rnc
    if start+18 > len(image):
        return None
    size, packed, count = struct.unpack_from('>IIH', image, start+4)
    if (not 0 < size <= 2*1024*1024 or not 0 < packed <= 2*1024*1024
            or count != (size+8191)//8192 or start+18+2*count+packed > len(image)):
        return None
    layout = rnc.chunked(image, start, chunk_bytes=8192)
    if layout is None or layout['end'] > start+18+2*count+packed:
        return None
    return rnc.unpack_chunked(image, layout, check=check), layout['end']-start


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    """Pair checked compressed scores and controls using captured audio events."""
    import hashlib

    from .. import rnc
    from . import audio, rnc_adpcm, rnc_b1_audio, uv_sequences

    scores, banks = [], []
    pos = expanded = count = 0
    while (pos := image.find(b'RNC\x01', pos)) >= 0:
        start = pos
        pos += 4
        if start+18 > len(image):
            continue
        size, packed = struct.unpack_from('>II', image, start+4)
        if not 0 < size <= 2*1024*1024 or not 0 < packed <= 2*1024*1024 or start+18+packed > len(image):
            continue
        expanded += size
        if expanded > 512*1024*1024:
            return []
        check()
        try:
            raw, used = rnc.unpack_at(image, start, max_output=2*1024*1024, max_packed=2*1024*1024)
        except rnc.RncError:
            continue
        count += 1
        if not count % 128:
            progress(dict(phase='Checking captured music resources', done=start, total=len(image)))
        digest = hashlib.sha256(raw).hexdigest()
        rows = score_rows(raw, check=check)
        if rows:
            scores.append((start, used, digest, raw, rows, False))
        if raw[:2] == b'B1':
            try:
                bank = audio.bank(raw, 0, check=check)
            except audio.BankError:
                continue
            if bank['programs']:
                banks.append((start, used, digest, raw, bank))
        if len(scores) > 32 or len(banks) > 32:
            return []
    # These paged streams do not use the standard RNC packed checksum; the
    # complete directory and its active player must also agree with RAM.
    pos = 0
    while (pos := image.find(b'RNC\x81', pos)) >= 0:
        start = pos
        pos += 4
        check()
        if start+8 > len(image):
            continue
        candidate_size = struct.unpack_from('>I', image, start+4)[0]
        if 0 < candidate_size <= 2*1024*1024:
            expanded += candidate_size
            if expanded > 512*1024*1024:
                return []
        try:
            decoded = _chunked_score(image, start, check=check)
        except rnc.RncError:
            continue
        if decoded is None:
            continue
        raw, used = decoded
        rows = score_rows(raw, check=check)
        if rows:
            scores.append((start, used, hashlib.sha256(raw).hexdigest(), raw, rows, True))
        if len(scores) > 32:
            return []
    # Some compressed control graphs use an output checksum instead of the
    # usual packed checksum. The existing B1 reader checks that checksum.
    pos = 0
    while any(item[-1] for item in scores) and (pos := image.find(b'RNC\x01', pos)) >= 0:
        start = pos
        pos += 4
        check()
        if start+12 > len(image):
            continue
        output_size, packed_size = struct.unpack_from('>II', image, start+4)
        if not 0 < output_size <= 2*1024*1024 or not 0 < packed_size <= 2*1024*1024:
            continue
        expanded += output_size
        if expanded > 512*1024*1024:
            return []
        try:
            raw, used, _ = rnc_b1_audio._read(image, start)
            bank = audio.bank(raw, 0, check=check)
        except (rnc.RncError, audio.BankError):
            continue
        if bank['programs'] and not any(item[0] == start for item in banks):
            banks.append((start, used, hashlib.sha256(raw).hexdigest(), raw, bank))
        if len(banks) > 32:
            return []
    result = []
    wave_bases = {}
    for start, used, digest, raw, rows, chunked in scores:
        links = set()
        for ram in snapshots:
            starts = set()
            for row in rows:
                needle = raw[row['offset']:row['offset']+row['size']]
                at = ram.find(needle)
                while at >= 0 and len(starts) < 1024:
                    starts.add(0x80000000+at)
                    at = ram.find(needle, at+1)
            if len(starts) >= 1024:
                continue
            if not starts:
                continue
            for control, csize, cdigest, decoded, bank in banks:
                captures = _bank_capture(ram, decoded, bank, check=check) if not chunked else []
                if chunked:
                    try:
                        checked_controls, _, _ = rnc_b1_audio._read(image, control)
                    except (rnc.RncError, audio.BankError):
                        continue
                    if checked_controls != decoded:
                        continue
                    event_lists = [compact_midi.sequence(raw[row['offset']:row['offset']+row['size']])[1]
                                   for row in rows]
                    if not uv_sequences._bank_covers(event_lists, bank['programs']):
                        continue
                    ranges = [(address, address+row['size']) for row in rows
                              for address in starts
                              if ram[address-0x80000000:address-0x80000000+row['size']]
                              == raw[row['offset']:row['offset']+row['size']]]
                    if player_link(ram, ranges, decoded, check=check):
                        if control not in wave_bases:
                            wave_bases[control] = rnc_adpcm.wave_base(image, bank['samples'], check)
                        wave = wave_bases[control]
                        if wave is not None:
                            captures.append((None, wave))
                for bank_address, wave in captures:
                    if not chunked and not queue_link(ram, starts, bank_address, check=check):
                        continue
                    span = max(s['relative_offset']+s['size'] for s in bank['samples'])
                    if (wave+span > len(image) or not audio._fits(image, bank, wave, [audio.MAX_HEADER_CHECKS], check)
                            or any(not any(image[wave+s['relative_offset']:wave+s['relative_offset']+min(512, s['size'])])
                                   for s in bank['samples'])):
                        continue
                    links.add((control, csize, cdigest, wave, span, hashlib.sha256(image[wave:wave+span]).hexdigest()))
        if len(links) != 1:
            continue
        control, csize, cdigest, wave, span, wdigest = links.pop()
        result.append(dict(offset=start, size=used, digest=digest, kind='music sequence', media='audio',
                           layout=LAYOUT, chunked=chunked, audio_kind='indexed sample directory',
                           label='Captured music sequences', confidence='validated', sequences=rows,
                           control=control, control_size=csize, control_digest=cdigest,
                           table_offset=wave, table_size=span, table_digest=wdigest,
                           samples=[dict(size=row['size'], codec='Nintendo compact MIDI',
                                         label=f'Sequence {i}', preview_available=bool(row['notes']))
                                    for i, row in enumerate(rows)],
                           reason=('A captured player links this sequence and relocated bank; the other directory entries '
                                   'use the same bank by inference.' if chunked else
                                   'A captured audio event queue links this checked sequence directory and bank; '
                                   'all relocated instrument samples match the cartridge table.'),
                           preview_settings=dict(source='rom', format='auto', offset=start)))
    return result


def preview(image, asset, selection):
    import base64
    import hashlib

    from .. import formats, rnc
    from . import audio, compact_midi_render, uv_sequences

    start_seconds = formats.integer(selection.get('start_seconds', 0), 'Preview start (seconds)', 0, 3600)
    try:
        if asset.get('chunked'):
            from . import rnc_b1_audio
            raw, used = _chunked_score(image, asset['offset'])
            controls, cused, _ = rnc_b1_audio._read(image, asset['control'])
        else:
            raw, used = rnc.unpack_at(image, asset['offset'], max_output=2*1024*1024, max_packed=2*1024*1024)
            try:
                controls, cused = rnc.unpack_at(image, asset['control'], max_output=2*1024*1024,
                                                max_packed=2*1024*1024)
            except rnc.RncError:
                # A checked player can link a standard score to a control
                # graph whose RNC checksum covers its output instead.
                from . import rnc_b1_audio
                controls, cused, _ = rnc_b1_audio._read(image, asset['control'])
        wave, span = asset['table_offset'], asset['table_size']
        if (used != asset['size'] or hashlib.sha256(raw).hexdigest() != asset['digest']
                or cused != asset['control_size'] or hashlib.sha256(controls).hexdigest() != asset['control_digest']
                or wave < 0 or span < 0 or wave+span > len(image)
                or hashlib.sha256(image[wave:wave+span]).hexdigest() != asset['table_digest']):
            raise ValueError
        rows = score_rows(raw)
        if rows != asset['sequences']:
            raise ValueError
        index = formats.integer(selection.get('sample', 0), 'Sequence', 0, len(rows)-1)
        bank = audio.bank(controls, 0)
        row = rows[index]
        division, events = compact_midi.sequence(raw[row['offset']:row['offset']+row['size']])
        pcm, stats = compact_midi_render.render(image, wave, division, events,
                                                uv_sequences.note_voices(events, bank['programs'],
                                                    instrument_count=bank['instrument_counts'][0]),
                                                book_image=controls, start_seconds=start_seconds)
    except (KeyError, TypeError, ValueError, rnc.RncError, audio.BankError):
        raise formats.AssetError('The captured music resources changed. Scan ROM Explorer again.') from None
    payload, details = formats.pcm(pcm, dict(format='pcm-s16le', channels=2, rate=compact_midi_render.RATE,
                                            length=len(pcm)))
    details.update(stats, format='Nintendo compact MIDI', sample=index,
                   note='Single-pass captured-bank preview; instruments, envelopes and looping may differ.')
    return dict(media='audio', mime='audio/wav', data_url='data:audio/wav;base64,'+base64.b64encode(payload).decode(),
                details=details, settings=dict(asset['preview_settings'], sample=index, start_seconds=start_seconds))
