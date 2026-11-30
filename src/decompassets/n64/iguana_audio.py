"""Audio resources paired by the Iguana cartridge directory."""

import base64
import hashlib
import re
import struct

from .. import formats, rnc
from . import audio, compact_midi, compact_midi_render, dean_audio, dean_codec, iguana_archive, uv_sequences

_BANK_REASON = 'The named control and wave files, relocated pointer graph and sample frames agree.'
_DEAN_REASON = 'The named commentary file has a complete indexed directory of DEAN stream extents.'
_SEQUENCE_REASON = 'The named sound file contains bounded compact MIDI sequences paired with the first music bank.'


def _bank(image, offset, start, end, wave, wave_end, check):
    if offset+8>end:
        return None
    relative = offset-start
    pointer = int.from_bytes(image[offset+4:offset+8], 'big')-relative
    first = max(4096, (pointer-(end-offset)+4096)&~4095)
    last = pointer&~4095
    if last-first>audio.MAX_CONTROL:
        return None
    banks = []
    for base in range(first,last+1,4096):
        try:
            info = audio.bank(image, offset, relocation_base=base+relative, control_end=end, check=check)
        except audio.BankError:
            continue
        info['corroborated'] = True
        if (all(sample['relative_offset']+sample['size']<=wave_end-wave for sample in info['samples'])
                and audio._fits(image, info, wave, [audio.MAX_HEADER_CHECKS], check)):
            banks.append((base+relative,info))
    return banks[0] if len(banks)==1 else None


def _partial_bank(image, offset, start, end, wave, wave_end, check, dean=None):
    """Keep individually verified samples when other bank records use unknown books."""
    if offset+8 > end:
        return None
    relative = offset-start
    pointer = int.from_bytes(image[offset+4:offset+8], 'big')-relative
    first = max(4096, (pointer-(end-offset)+4096)&~4095)
    last = pointer&~4095
    if last-first > audio.MAX_CONTROL:
        return None
    candidates = []
    for base in range(first, last+1, 4096):
        try:
            info = audio.bank(image, offset, relocation_base=base+relative, control_end=end,
                              sample_only=True, partial_samples=True,
                              dean_codebooks=dean['anchor'] if dean else None, check=check)
        except audio.BankError:
            continue
        samples = []
        for sample in info['samples']:
            check()
            if sample['relative_offset']+sample['size'] > wave_end-wave:
                continue
            if sample['codec'] == 'Acclaim DEAN':
                start_at = wave+sample['relative_offset']
                try:
                    payload = image[start_at:start_at+sample['size']]
                    bits = dean_codec._Bits(payload[:max(0, len(payload)//2*2-2)])
                    for _ in dean_codec.BANDS:
                        bits.read(6)
                    dean_codec._coefficients(bits, dean['books'], 1, 256)
                except formats.AssetError:
                    continue
            elif not audio._fits(image, dict(offset=0, size=0, samples=[sample]), wave,
                                 [audio.MAX_HEADER_CHECKS], check):
                continue
            samples.append(dict(sample, offset=wave+sample['relative_offset']))
        if len({(item['offset'], item['size']) for item in samples}) >= 8:
            candidates.append((base+relative, info, samples))
    return candidates[0] if len(candidates) == 1 else None


def _banks(image, control, waves, *, check, dean=None):
    start, end = control
    wave, wave_end = waves
    if not 8 <= end-start <= audio.MAX_CONTROL:
        return []
    output = []
    for hit in re.compile(b'B1').finditer(image, start, end):
        check()
        offset = hit.start()
        if (offset-start)%4:
            continue
        verified = _bank(image,offset,start,end,wave,wave_end,check)
        partial = None if verified else _partial_bank(image,offset,start,end,wave,wave_end,check,dean)
        if verified:
            relocation, info = verified
            samples = [dict(s,offset=wave+s['relative_offset']) for s in info['samples']]
        elif partial:
            relocation, info, samples = partial
        else:
            continue
        mixed = bool(dean and any(sample['codec'] == 'Acclaim DEAN' for sample in samples))
        item = dict(offset=offset,size=info['size'],kind='audio',media='audio',audio_kind='sample bank',
                    label='Iguana music wave bank',confidence='validated',
                    reason=(_BANK_REASON if not partial else
                            'Named files and verified sample records agree; other records remain unsupported.'),
                    table_offset=wave, control_end=end, relocation=relocation, samples=samples,
                    partial_control=bool(partial),
                    preview_settings=dict(format='auto',source='rom',offset=offset))
        if mixed:
            item.update(layout='iguana-mixed-bank', dean_program=dean['offset'],
                        dean_program_size=dean['packed'], dean_program_digest=dean['digest'])
            item['reason'] += ' DEAN clips have their first frame checked; playback validates the rest.'
        output.append(item)
    return output


def _chunked_bank(image, control, waves, check):
    """Pair a complete decoded control graph with individually checked sample frames."""
    start, end = control
    wave, wave_end = waves
    layout = rnc.chunked(image, start)
    if not layout or layout['end'] > end or layout['size'] > audio.MAX_CONTROL:
        return None
    try:
        raw = rnc.unpack_chunked(image, layout, check=check)
        info = audio.bank(raw, 0, sample_only=True, partial_samples=True, check=check)
    except (rnc.RncError, audio.BankError):
        return None
    samples = []
    for sample in info['samples']:
        check()
        if (sample['relative_offset']+sample['size'] <= wave_end-wave
                and audio._fits(image, dict(offset=0, size=0, samples=[sample]), wave,
                                [audio.MAX_HEADER_CHECKS], check)):
            samples.append(dict(sample, offset=wave+sample['relative_offset']))
    if not samples:
        return None
    return dict(offset=start, size=end-start, kind='audio', media='audio', audio_kind='sample bank',
                layout='iguana-chunked-bank', label='Compressed control sample bank', confidence='validated',
                reason='The named control and wave files agree on bounded sample records and every supported frame.',
                samples=samples, unsupported_samples=len(info['samples'])-len(samples),
                control_end=end, table_offset=wave, control_digest=hashlib.sha256(raw).hexdigest(),
                preview_settings=dict(format='auto', source='rom', offset=start))


def _dean_rows(image, start, end, codebooks, check):
    if end-start < 12:
        return []
    count, = struct.unpack_from('>I', image, start)
    cursor = start+4+4*count
    if not 2<=count<=2048 or cursor>=end:
        return []
    result = []
    for index in range(count):
        check()
        offset = start+int.from_bytes(image[start+4+index*4:start+8+index*4], 'big')
        if offset!=cursor or offset+12>end:
            return []
        rate, frames, length = dean_audio.ROW.unpack_from(image, offset)
        payload_end = offset+12+length
        cursor = min(end,start+((payload_end-start+3)&~3))
        if (not 4000<=rate<=48000 or not 2<=frames<=65536 or not 4<=length<=dean_audio.MAX_ENTRY
                or payload_end>end or any(image[payload_end:cursor])):
            return []
        sample = dict(offset=offset+12,size=length,codec='Acclaim DEAN',rate=rate,label=f'Clip {index+1}',
                      samples=(frames-1)*dean_codec.BLOCK_SAMPLES,preview_available=codebooks is not None)
        result.append(dict(offset=offset,size=cursor-offset,kind='audio',media='audio',
                           audio_kind='dean stream',layout='iguana-dean',label=f'Iguana commentary clip {index+1}',
                           confidence='validated',reason=_DEAN_REASON,samples=[sample],dean_codebooks=codebooks,
                           table_offset=start,table_confidence='Verified resource directory',
                           preview_settings=dict(format='auto',source='rom',offset=offset)))
    return result if cursor==end else []


def _sequences(image, start, end, bank, check):
    if end-start<16:
        return None
    groups, first, second, extent = struct.unpack_from('>4I',image,start)
    if groups!=2 or first!=16 or not first<second<=extent-4 or extent!=end-start:
        return None
    at = start+second
    count, = struct.unpack_from('>I',image,at)
    if not 1<=count<=128 or at+4+4*count>=end:
        return None
    offsets = struct.unpack_from(f'>{count}I',image,at+4)
    table_end = at+4+count*4
    if (tuple(sorted(set(offsets)))!=offsets or offsets[0]<table_end-at
            or offsets[-1]>=end-at or offsets[0]-table_end+at not in (0,4,8)):
        return None
    padding = image[table_end:at+offsets[0]]
    if padding and (int.from_bytes(padding[:4],'big')!=end-at or any(padding[4:])):
        return None
    samples = []
    for index,(lo,hi) in enumerate(zip(offsets,(*offsets[1:],end-at))):
        check()
        if lo%4 or not 0<hi-lo<=256*1024:
            return None
        decoded = compact_midi.sequence(image[at+lo:at+hi])
        if decoded is None:
            return None
        _, events = decoded
        has_notes = any(event.status&0xf0==0x90 and event.duration and event.data[1] for event in events)
        samples.append(dict(offset=at+lo,size=hi-lo,codec='Nintendo compact MIDI',label=f'Sequence {index+1}',
                            preview_available=has_notes))
    return dict(offset=at,size=end-at,kind='music sequence',media='audio',audio_kind='indexed sample directory',
                layout='iguana-compact-midi',label='Iguana music sequences',confidence='validated',
                reason=_SEQUENCE_REASON,samples=samples,control=bank['offset'],control_end=bank['control_end'],
                table_offset=bank['table_offset'],relocation=bank['relocation'],
                preview_settings=dict(format='auto',source='rom',offset=at))


def _chunked_sequences(image, member, bank, check):
    start, end = member
    layout = rnc.chunked(image, start)
    if not layout or layout['end'] > end or layout['size'] > 4 * 1024 * 1024 or bank['unsupported_samples']:
        return None
    try:
        raw = rnc.unpack_chunked(image, layout, check=check)
        controls_layout = rnc.chunked(image, bank['offset'])
        if not controls_layout or controls_layout['end'] > bank['control_end']:
            return None
        controls = rnc.unpack_chunked(image, controls_layout, check=check)
        audio.bank(controls, 0, check=check)
    except (rnc.RncError, audio.BankError):
        return None
    dummy = dict(offset=bank['offset'], control_end=bank['control_end'],
                 table_offset=bank['table_offset'], relocation=0)
    sequence = _sequences(raw, 0, len(raw), dummy, check)
    if not sequence:
        return None
    sequence.update(offset=start, size=end-start, layout='iguana-chunked-midi',
                    sequence_digest=hashlib.sha256(raw).hexdigest(),
                    control_digest=bank['control_digest'],
                    preview_settings=dict(format='auto', source='rom', offset=start))
    return sequence


def _dean_program(image, directory, check):
    """Verify codebooks in a checksum-checked program following the directory's members."""
    if not directory:
        return None
    at = max(end for _, end in directory.values())
    if image[at:at+4] != b'RNC\x01':
        return None
    check()
    try:
        program, packed = rnc.unpack_at(image, at, max_output=4*1024*1024, max_packed=4*1024*1024)
    except rnc.RncError:
        return None
    anchor = dean_codec.table_offset(program, linked_program=True)
    if anchor is None:
        return None
    _, books = dean_codec._tables(program, anchor, linked_program=True)
    return dict(offset=at, packed=packed, anchor=anchor, books=books, digest=hashlib.sha256(program).hexdigest())


def _trailing_dean_codebooks(image, directory, check):
    """Find one checksum-verified program with decoder tables after a frontend archive."""
    if b'bin/frontend.bin' not in directory or b'audio/pbpsfx.rax' not in directory:
        return None
    start = max(end for _, end in directory.values())
    limit = min(len(image), start + 4*1024*1024)
    candidates = []
    count = 0
    for hit in re.finditer(rb'RNC\x01', image[start:limit]):
        check()
        count += 1
        if count > 128:
            return None
        at = start + hit.start()
        if at % 4 or at+18 > len(image):
            continue
        size = 18 + int.from_bytes(image[at+8:at+12], 'big')
        if not 18 < size <= 4*1024*1024 or at+size > len(image):
            continue
        try:
            program = iguana_archive.unpack_program(bytes(image[at:at+size]))
        except rnc.RncError:
            continue
        anchor = dean_codec.table_offset(program, linked_program=True)
        if anchor is not None:
            candidates.append(((at, at+size), anchor))
            if len(candidates) > 1:
                return None
    return candidates[0] if len(candidates) == 1 else None


def regions(image, *, check=lambda:None, progress=lambda _:None):
    assets = []
    for directory in iguana_archive.directories(image,check=check):
        dean = _dean_program(image, directory, check)
        frontend = b'bin/frontend.bin' in directory
        alternate = frontend and b'audio/music.ctl' in directory and b'audio/music.tbl' in directory
        control = directory.get(b'audio/music.ctl' if alternate else
                                b'sound/music.ctj' if frontend else b'data/sound/music.ctl')
        waves = directory.get(b'audio/music.tbl' if alternate else
                              b'sound/music.tbj' if frontend else b'data/sound/music.tbl')
        if control and waves:
            banks = _banks(image,control,waves,check=check,dean=dean)
            if not banks and (chunked := _chunked_bank(image, control, waves, check)):
                banks = [chunked]
            # The sequential sized-archive reader publishes these sample banks.
            if not alternate:
                assets.extend(banks)
            prefix = b'audio/' if alternate else b'sound/' if frontend else b'data/sound/'
            members = [span for name, span in directory.items() if name.startswith(prefix) and name.endswith(b'.fsd')]
            complete = [bank for bank in banks if not bank.get('partial_control')]
            if frontend and len(members) == 1:
                candidates = []
                for bank in complete:
                    catalog = _sequences(image, *members[0], bank, check)
                    if not catalog:
                        continue
                    try:
                        parsed = audio.bank(image, bank['offset'], relocation_base=bank['relocation'],
                                            control_end=bank['control_end'], check=check)
                    except audio.BankError:
                        continue
                    scores = [compact_midi.sequence(image[s['offset']:s['offset']+s['size']])[1]
                              for s in catalog['samples'] if s['preview_available']]
                    voices = [list(uv_sequences.note_voices(events, parsed['programs'],
                                   instrument_count=parsed['instrument_counts'][0])) for events in scores]
                    if voices and all(group and all(voice is not None for _, voice in group) for group in voices):
                        candidates.append(catalog)
                if len(candidates) == 1:
                    catalog = candidates[0]
                    catalog['confidence'] = 'inferred'
                    catalog['reason'] = ('The named sequence file validates and exactly one checked music bank '
                                         'covers its notes; the runtime bank selection is not established.')
                    assets.append(catalog)
            elif len(complete) == 1 and len(members) == 1:
                if complete[0].get('layout') == 'iguana-chunked-bank':
                    catalog = _chunked_sequences(image, members[0], complete[0], check)
                else:
                    catalog = _sequences(image, *members[0], complete[0], check)
                if catalog:
                    assets.append(catalog)
        if (effects := directory.get(b'data/sound/sfx.ctl')) and (waves := directory.get(b'data/sound/sfx.tbl')):
            if chunked := _chunked_bank(image, effects, waves, check):
                assets.append(chunked)
        commentary = directory.get(b'data/sound/pbpsfx.bin') or directory.get(b'audio/pbpsfx.rax')
        if commentary:
            book = dean_codec.table_offset(image)
            linked_program = book is None
            program_span = directory.get(b'code.bin')
            if book is None and not program_span and (trailing := _trailing_dean_codebooks(image, directory, check)):
                program_span, book = trailing
            if book is None and program_span and program_span[1]-program_span[0]<=rnc.MAX_OUTPUT:
                try:
                    program = iguana_archive.unpack_program(bytes(image[slice(*program_span)]))
                except rnc.RncError:
                    pass
                else:
                    book = dean_codec.table_offset(program,linked_program=True)
            clips = _dean_rows(image,*commentary,book,check)
            if book is not None and linked_program:
                for clip in clips:
                    clip['dean_program'] = program_span
            assets.extend(clips)
    return assets


def preview(image, asset, selection):
    index = formats.integer(selection.get('sample',0),'Sample',0,len(asset['samples'])-1)
    settings = dict(asset['preview_settings'],sample=index)
    selected = asset['samples'][index]
    if asset['layout']=='iguana-mixed-bank':
        if selected['codec'] != 'Acclaim DEAN':
            return audio.preview(image, asset, selection)
        try:
            program, packed = rnc.unpack_at(image, asset['dean_program'], max_output=4*1024*1024,
                                            max_packed=4*1024*1024)
        except rnc.RncError as exc:
            raise formats.AssetError('The compressed audio codebooks changed. Rescan ROM Explorer.') from exc
        if packed != asset['dean_program_size'] or hashlib.sha256(program).hexdigest() != asset['dean_program_digest']:
            raise formats.AssetError('The compressed audio codebooks changed. Rescan ROM Explorer.')
        start = selected['offset']
        if not 0 <= start < start+selected['size'] <= len(image):
            raise formats.AssetError('The compressed audio clip changed. Rescan ROM Explorer.')
        return dean_audio.render_clip(program, selected['dean_codebooks'], image[start:start+selected['size']],
                                      selected['rate'], selected['dean_frames'], settings, linked_program=True)
    if asset['layout']=='iguana-chunked-midi':
        sequence_layout = rnc.chunked(image, asset['offset'])
        control_layout = rnc.chunked(image, asset['control'])
        if (not sequence_layout or sequence_layout['end'] > asset['offset']+asset['size']
                or sequence_layout['size'] > 4*1024*1024 or not control_layout
                or control_layout['end'] > asset['control_end'] or control_layout['size'] > audio.MAX_CONTROL):
            raise formats.AssetError('The compressed music resources changed. Rescan ROM Explorer.')
        try:
            sequences = rnc.unpack_chunked(image, sequence_layout)
            controls = rnc.unpack_chunked(image, control_layout)
            if (hashlib.sha256(sequences).hexdigest() != asset['sequence_digest']
                    or hashlib.sha256(controls).hexdigest() != asset['control_digest']):
                raise ValueError
            bank = audio.bank(controls, 0)
            start = selected['offset']
            score = compact_midi.sequence(sequences[start:start+selected['size']])
            if score is None:
                raise ValueError
        except (rnc.RncError, audio.BankError, ValueError) as exc:
            raise formats.AssetError('The compressed music resources changed. Rescan ROM Explorer.') from exc
        division, events = score
        pcm, stats = compact_midi_render.render(image, asset['table_offset'], division, events,
            uv_sequences.note_voices(events, bank['programs'], instrument_count=bank['instrument_counts'][0]),
            book_image=controls, start_seconds=selection.get('start_seconds', 0))
        wav, details = formats.pcm(pcm, dict(format='pcm-s16le', channels=2, rate=compact_midi_render.RATE, length=len(pcm)))
        details.update(stats, format='Nintendo compact MIDI', sample=index,
                       note='Single-pass sample-backed preview. Envelopes and bends during held notes can differ.')
        return dict(media='audio', mime='audio/wav', details=details, settings=settings,
                    data_url='data:audio/wav;base64,'+base64.b64encode(wav).decode('ascii'))
    if asset['layout']=='iguana-chunked-bank':
        layout = rnc.chunked(image, asset['offset'])
        if not layout or layout['end'] > asset['control_end'] or layout['size'] > audio.MAX_CONTROL:
            raise formats.AssetError('The compressed control bank changed. Rescan ROM Explorer.')
        try:
            controls = rnc.unpack_chunked(image, layout)
        except rnc.RncError as exc:
            raise formats.AssetError('The compressed control bank changed. Rescan ROM Explorer.') from exc
        if hashlib.sha256(controls).hexdigest() != asset['control_digest']:
            raise formats.AssetError('The compressed control bank changed. Rescan ROM Explorer.')
        return audio.preview(image, asset, selection, book_image=controls)
    if asset['layout']=='iguana-dean':
        rate, frames, length = dean_audio.ROW.unpack_from(image, asset['offset'])
        if (selected['rate'],selected['size'],selected['samples']) != (rate,length,(frames-1)*dean_codec.BLOCK_SAMPLES):
            raise formats.AssetError('The DEAN clip header changed. Rescan ROM Explorer.')
        start = selected['offset']
        if asset['dean_codebooks'] is None:
            return dict(media='metadata',title='Acclaim DEAN audio',fields={'Playback':'Codebooks unavailable'},
                        settings=settings)
        payload = image[start:start+length]
        source = image
        if span := asset.get('dean_program'):
            try:
                source = iguana_archive.unpack_program(bytes(image[slice(*span)]))
            except rnc.RncError as exc:
                raise formats.AssetError('The Iguana program codebooks changed. Rescan ROM Explorer.') from exc
        return dean_audio.render_clip(source,asset['dean_codebooks'],payload,rate,frames,settings,
                                      linked_program=bool(span))
    try:
        bank = audio.bank(image,asset['control'],relocation_base=asset['relocation'],control_end=asset['control_end'])
    except audio.BankError as exc:
        raise formats.AssetError('The Iguana music bank changed. Rescan ROM Explorer.') from exc
    start = selected['offset']
    score = compact_midi.sequence(image[start:start+selected['size']])
    if score is None:
        raise formats.AssetError('The Iguana music sequence changed. Rescan ROM Explorer.')
    division, events = score
    pcm, stats = compact_midi_render.render(image,asset['table_offset'],division,events,
                                            uv_sequences.note_voices(events,bank['programs'],
                                                instrument_count=bank['instrument_counts'][0]),
                                            start_seconds=selection.get('start_seconds', 0))
    wav, details = formats.pcm(pcm,dict(format='pcm-s16le',channels=2,rate=compact_midi_render.RATE,length=len(pcm)))
    details.update(stats, format='Nintendo compact MIDI', sample=index,
                   note='Single-pass sample-backed preview. Envelopes and bends during held notes can differ.')
    if asset.get('confidence') == 'inferred':
        details['note'] += ' The instrument bank is inferred from note coverage; runtime selection is unverified.'
    return dict(media='audio',mime='audio/wav',details=details,settings=settings,
                data_url='data:audio/wav;base64,'+base64.b64encode(wav).decode('ascii'))
