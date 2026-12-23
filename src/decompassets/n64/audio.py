"""Source-assisted libultra B1 banks: bounded pointer graphs and explicit table evidence.

Control pointers are B1-relative or relocated by a checked wrapper. Sample offsets
are relative to a separate table.
ADPCM headers alone cannot locate that table. Verified loader arguments corroborate it;
a unique adjacent structural candidate stays explicitly tentative without that evidence.
"""
from __future__ import annotations

import base64
import io
import itertools
import re
import struct
import wave

from ..formats import MAX_BYTES, MAX_SECONDS, AssetError, integer

MAX_CONTROL = 1024*1024
MAX_CANDIDATES = 128
MAX_INSTRUMENTS = 1024  # Some effects banks index hundreds of sparse instrument slots.
MAX_SOUNDS = 4096
MAX_SAMPLES = 2048
MAX_TABLE_PROBES = 32
MAX_HEADER_CHECKS = 4*1024*1024
MIN_TAIL_FRAMES = 256
RELOCATED_BASE = 0x800000
B1_WRAPPER = struct.pack('>III', 1, RELOCATED_BASE+12, 0)


class BankError(ValueError):
    pass


class KeyMapError(BankError):
    """A bank has sample controls but no usable MIDI note mapping."""


def bank(image, offset, *, relocated=False, relocation_base=None, control_end=None, sample_only=False, partial_samples=False, dean_codebooks=None, check=lambda: None):
    """Check relocation flags, pointer graphs, predictor books and record extents."""
    if partial_samples and not sample_only:raise BankError('Partial banks are available only as samples.')
    if relocated and (offset < len(B1_WRAPPER) or image[offset-len(B1_WRAPPER):offset] != B1_WRAPPER):
        raise BankError('Missing relocated B1 wrapper.')
    end = offset+8
    if relocated:
        relocation_base = RELOCATED_BASE+len(B1_WRAPPER)
    expected_flag = int(relocation_base is not None)

    def resolve(value):
        return value-relocation_base if value and relocation_base is not None else value
    samples = {}; sounds = 0; visited = {}; programs = {}; extents = set(); instrument_counts = {}
    limit = min(len(image),offset+MAX_CONTROL,control_end if control_end is not None else len(image))

    def take(at, size, alignment=4):
        nonlocal end
        if at<4 or at%alignment or size<0 or offset+at+size>limit:raise BankError('Invalid bank pointer or extent.')
        end=max(end,offset+at+size)
        return image[offset+at:offset+at+size]

    def pointer(at):return resolve(int.from_bytes(take(at,4),'big'))

    unmapped = set()

    def instrument(at, rate, bank_index, instrument_index):
        nonlocal sounds
        if not at:return
        key=(at,rate)
        if key in visited:
            programs[bank_index,instrument_index] = visited[key]
            return
        voices = []
        visited[key] = programs[bank_index,instrument_index] = voices
        head=take(at,16);count=int.from_bytes(head[14:16],'big')
        if head[0]>127 or head[1]>127 or head[3]!=expected_flag or not 1<=count<=MAX_SOUNDS:raise BankError('Invalid instrument.')
        take(at,16+count*4)
        for index in range(count):
            check();sounds+=1
            if sounds>MAX_SOUNDS:raise BankError('Bank sound limit reached.')
            sound=pointer(at+16+index*4)
            if not sound:continue
            data=take(sound,16);envelope,keymap,wavetable=struct.unpack_from('>III',data)
            envelope,keymap,wavetable=map(resolve,(envelope,keymap,wavetable))
            if data[12]>127 or data[13]>127 or data[14]!=expected_flag:raise BankError('Invalid sound flags or gain.')
            env=take(envelope,16);keys=take(keymap,6,2)
            if any(value < -1 for value in struct.unpack_from('>iii',env)) or env[12]>127 or env[13]>127:raise BankError('Invalid envelope.')
            playable = keys[0] <= keys[1] and keys[2] <= keys[3] and max(keys[:5]) <= 127
            if not playable:
                if not sample_only:
                    raise KeyMapError('Invalid key map.')
                unmapped.add(keymap)
            sample_key = wavetable, rate
            if playable and not sample_only:
                voices.append(dict(sample_key=sample_key, velocity_range=tuple(keys[:2]), key_range=tuple(keys[2:4]),
                               key_base=keys[4], detune=keys[5] if keys[5] < 128 else keys[5]-256,
                               volume=data[13]*head[0]/127**2, pan=max(0, min(127, data[12]+head[1]-64))))
            if sample_key in samples:continue
            data=take(wavetable,20);base,length=struct.unpack_from('>II',data);codec,flags=data[8:10]
            loop,book=map(resolve,struct.unpack_from('>II',data,12))
            if codec not in (0,1) or flags!=expected_flag or not 0<length<=MAX_BYTES:raise BankError('Invalid wavetable.')
            sample=dict(relative_offset=base,size=length,rate=rate,codec='N64 VADPCM' if codec==0 else 'PCM16 big endian',
                        bank=bank_index,instrument=instrument_index,sound=index,key_base=keys[4])
            if partial_samples:
                extents.add((base,length))
                if len(extents)>4096:raise BankError('Bank sample limit reached.')
            if codec==0:
                order,predictors=struct.unpack('>II',take(book,8))
                if order!=2 or not 1<=predictors<=8:
                    if dean_codebooks is not None and (order, predictors) == (1, 1):
                        tag, block, frames, declared = struct.unpack('>4sIII', take(book+8,16))
                        if (tag == b'DEAN' and block == 256 and 2 <= frames <= 65536
                                and length <= declared <= length+8 and declared <= MAX_BYTES):
                            # The ALWaveTable length is rounded down to nine-byte
                            # ADPCM frames; the DEAN header keeps its exact size.
                            if partial_samples:
                                extents.discard((base, length))
                                extents.add((base, declared))
                            sample.update(codec='Acclaim DEAN', dean_codebooks=dean_codebooks,
                                          dean_frames=frames, size=declared, samples=(frames-1)*128)
                            samples[sample_key] = sample
                            continue
                    if partial_samples:continue
                    raise BankError('Unsupported ADPCM book.')
                # Some bank builders retain an even-byte pad after odd frame counts.
                if length%9 not in (0,1) or length<9 or length%9==1 and length%2:
                    if partial_samples:continue
                    raise BankError('ADPCM needs complete nine-byte frames, with at most an even-byte pad.')
                take(book,8+order*predictors*16)
                sample.update(book_offset=offset+book+8,predictors=predictors,samples=length//9*16,encoded_size=length//9*9)
            else:
                if partial_samples:continue
                if length%2:raise BankError('PCM needs complete samples.')
                sample['samples']=length//2
            if loop:
                start,finish,count=struct.unpack_from('>III',take(loop,44 if codec==0 else 12))
                if not start<=finish<=sample['samples']:
                    if partial_samples:continue
                    raise BankError('Loop exceeds sample extent.')
                sample['loop']=dict(start=start,end=finish,count=count)
            samples[sample_key]=sample
            if len(samples)>(4096 if partial_samples else MAX_SAMPLES):raise BankError('Bank sample limit reached.')

    if offset+8>len(image) or image[offset:offset+2]!=b'B1':raise BankError('Not a B1 bank.')
    count=int.from_bytes(image[offset+2:offset+4],'big')
    if not 1<=count<=128:raise BankError('Invalid bank count.')
    take(4,count*4)
    for index in range(count):
        at=pointer(4+index*4);header=take(at,12)
        instruments,flags,pad,rate,percussion=struct.unpack('>HBBII',header)
        if flags!=expected_flag or pad or not 0<=instruments<=MAX_INSTRUMENTS or not 1000<=rate<=192000:raise BankError('Invalid bank header.')
        instrument_counts[index] = instruments
        take(at,12+instruments*4)
        instrument(resolve(percussion),rate,index,'percussion')
        for number in range(instruments):instrument(pointer(at+12+number*4),rate,index,number)
    if not samples:raise BankError('Bank has no supported samples.')
    if sample_only and not partial_samples and len(unmapped) < 2:
        raise KeyMapError('A single invalid key map does not establish a sample-only bank.')
    for voices in visited.values():
        for voice in voices:
            voice['sample'] = samples[voice.pop('sample_key')]
    result = dict(offset=offset,size=end-offset,samples=list(samples.values()),sound_count=sounds,programs=programs,
                  instrument_counts=instrument_counts)
    if partial_samples:result['extents'] = sorted(extents)
    return result


def loader_tables(image, context, *, check=lambda: None):
    """Read constant arguments to named or structurally verified B1 relocators.

    Finding them needs a reader of MIPS code, which this library doesn't have: the caller passes one as
    `context['read_code']` (decompdecomp's `arch.mips_assets.read`). Without one, no loader evidence is used.
    """
    read=context.get('read_code')
    if read is None:return {}
    functions=context.get('functions',[])
    targets={f['vram'] for f in functions if f['name'].lstrip('_')=='alBnkfNew'}
    targets.update(s['address'] for s in context.get('symbols',[]) if s['name'].lstrip('_')=='alBnkfNew')
    named = targets.copy()
    for f in functions:
        check()
        offset, size = f.get('rom_offset'), f['size']
        if offset is not None and 0x70 <= size <= 0x280 and not size % 4 and 0 <= offset <= len(image)-size:
            words = [word for word, in struct.iter_unpack('>I', image[offset:offset+size])]
            if _guards_b1(words):
                targets.add(f['vram'])
    if not targets:return {}
    needles=[struct.pack('>I',3<<26 | (target>>2)&0x3ffffff) for target in targets]
    result={}
    for f in functions:
        check();offset=f.get('rom_offset')
        if offset is None or not 0<=offset<offset+f['size']<=len(image):continue
        code=image[offset:offset+min(f['size'],128*1024)]
        if not any(needle in code for needle in needles):continue
        for event in read(f['vram'],code,gp=context.get('gp',0),check=check)['events']:
            if event['kind']!='call' or event.get('target') not in targets:continue
            value=event['args'][1]
            if not value or value['kind']!='constant':continue
            base=value['value']
            # The audio DMA callback can accept an uncached cartridge address.
            if 0xb0000000<=base<0xb0000000+len(image):
                base-=0xb0000000
            if not 0<=base<len(image):continue
            result.setdefault(base,[]).append(dict(function=f['name'],instruction=event['instruction'],role='sample-table argument',
                                                   adjacent_control=event['target'] not in named,
                                                   reason='The B1 relocator receives a constant sample-table argument.'))
    return result


def _guards_b1(words):
    bases = {4, *(word >> 11 & 31 for word in words[:9] if word & 0xffff07ff == 0x00800021)}
    for i, signature in enumerate(words[:-2]):
        base = signature >> 21 & 31
        magic = words[i+1]
        if base not in bases or signature & 0xfc00ffff != 0x84000000 or magic & 0xffe0ffff != 0x24004231:
            continue
        if any(branch >> 26 == 5 and branch >> 21 & 31 == signature >> 16 & 31
               and branch >> 16 & 31 == magic >> 16 & 31 for branch in words[i+2:i+4]):
            return any(word & 0xffe0ffff == (0x84000002 | base << 21) for word in words[i+2:])
    return False


def _forwarded_control(events, pi_transfers, relocators):
    """Check a wrapper's control ROM argument, length and wave address reach their proper uses."""
    calls = [event for event in events if event['kind'] == 'call']
    for index, copy in enumerate(calls):
        if copy['target'] not in pi_transfers or len(copy['args']) < 6:
            continue
        source, buffer, size = copy['args'][3:6]
        if not (source and source['kind']=='argument' and source['value']==0 and not source['offset']
                and size and size['kind']=='argument' and size['value']==1 and not size['offset'] and buffer):
            continue
        # The wrapper may wait for the DMA completion message before relocating.
        for link in calls[index+1:index+4]:
            if link['block'] != copy['block'] or link['target'] not in relocators or len(link['args']) < 2:
                continue
            control, wave = link['args'][:2]
            if not (control and control['kind']=='memory' and not control.get('offset', 0) and wave and wave['kind']=='argument'
                    and wave['value']==3 and not wave['offset']):
                continue
            load = next((event for event in events if event['kind']=='load' and event['width']==4
                         and event['instruction']==control['value']), None)
            place = load and load['place']
            if not place or place['kind']!='constant' or not copy['instruction'] < load['instruction'] < link['instruction']:
                continue
            stores = [event for event in events if event['kind'] == 'store'
                      and event['block'] == copy['block'] and event['instruction'] < load['instruction']
                      and event['place'] and event['place']['kind'] == 'constant'
                      and event['place']['value'] == place['value']]
            written = max(stores, key=lambda event: event['instruction']) if stores else None
            if (written and written['instruction'] < copy['instruction'] and written['width'] == 4
                    and written['value'] and all(written['value'].get(key) == buffer.get(key)
                                                 for key in ('kind', 'value', 'offset'))):
                return True
    return False


def _copied_tables(image, context, check):
    """Pair a copied B1 graph with the sample address passed to its relocator."""
    read = context.get('read_code')
    if read is None:
        return {}
    functions = {}
    for fn in context.get('functions', ()):
        check()
        if (start := fn.get('rom_offset')) is not None and 0 <= start < start+fn['size'] <= len(image):
            functions.setdefault(fn['vram'], []).append(fn)
    relocators, transfers, pi_transfers = set(), set(), set()
    for pc, rows in functions.items():
        if len(rows) != 1 or not 0x70 <= rows[0]['size'] <= 0x280:
            continue
        start, size = rows[0]['rom_offset'], rows[0]['size']
        code = image[start:start+size]
        words = [word for word, in struct.iter_unpack('>I', code[:len(code)//4*4])]
        if _guards_b1(words):
            relocators.add(pc)
        if all(word in words for word in (
                0x00809021, 0x00a08821, 0x00c08021, 0xafb00014, 0x02403821, 0xafb10010)):
            transfers.add(pc)
        if all(word in words for word in (
                0x8fa40028, 0x8fa8002c, 0xa6020000, 0xae07000c, 0xae040008, 0xae080010)):
            pi_transfers.add(pc)
    if not relocators or not (transfers or pi_transfers):
        return {}
    needles = [struct.pack('>I', 0x0c000000 | ((pc >> 2) & 0x3ffffff)) for pc in relocators]
    result, wrappers = {}, set()
    for rows in functions.values():
        check()
        if len(rows) != 1 or rows[0]['size'] > 0x8000:
            continue
        fn = rows[0]
        start = fn['rom_offset']
        code = image[start:start+fn['size']]
        if not any(needle in code for needle in needles):
            continue
        events = read(fn['vram'], code, gp=context.get('gp', 0), check=check)['events']
        if pi_transfers and _forwarded_control(events, pi_transfers, relocators):
            wrappers.add(fn['vram'])
        loads = {e['instruction']: e for e in events if e['kind'] == 'load' and e['width'] == 4}
        calls = [e for e in events if e['kind'] == 'call']
        for copy, link in itertools.pairwise(calls):
            if (copy['target'] not in transfers or link['target'] not in relocators
                    or copy['block'] != link['block']
                    or not 0 < link['instruction']-copy['instruction'] <= 48):
                continue
            source, buffer, length = copy['args'][:3]
            used, table = link['args'][:2]
            if not (source and source['kind'] == 'constant' and length and length['kind'] == 'constant'
                    and buffer and used and used['kind'] == 'memory' and table and table['kind'] == 'constant'):
                continue
            control, base = source['value']-0xb0000000, table['value']-0xb0000000
            size = length['value']
            if not (0 <= control < control+size <= len(image) and 0 <= base < len(image)
                    and image[control:control+2] == b'B1'):
                continue
            load = loads.get(used['value'])
            place = load and load['place']
            if not place or place['kind'] != 'constant' or not copy['instruction'] < load['instruction'] < link['instruction']:
                continue
            if not any(e['place']['kind'] == 'constant' and e['place']['value'] == place['value']
                       and all(e['value'].get(k) == buffer.get(k) for k in ('kind', 'value', 'offset'))
                       for e in copy.get('memory', ())):
                continue
            result.setdefault(control, {}).setdefault(base, []).append(dict(
                function=fn['name'], instruction=link['instruction'], control_size=size,
                role='sample-table argument', reason='The B1 relocator receives the copied controls and the sample-table address.'))
    if wrappers:
        needles = [struct.pack('>I', 0x0c000000 | ((pc >> 2) & 0x3ffffff)) for pc in wrappers]
        for rows in functions.values():
            check()
            if len(rows)!=1 or rows[0]['size']>0x8000:
                continue
            fn = rows[0]
            start = fn['rom_offset']
            code = image[start:start+fn['size']]
            if not any(needle in code for needle in needles):
                continue
            for call in read(fn['vram'],code,gp=context.get('gp',0),check=check)['events']:
                if call['kind'] != 'call' or call['target'] not in wrappers or len(call['args']) < 4:
                    continue
                source, length, _, table = call['args'][:4]
                if not all(arg and arg['kind']=='constant' for arg in (source,length,table)):
                    continue
                control, base = source['value']-0xb0000000, table['value']-0xb0000000
                size = length['value']
                if (0 <= control < control+size <= len(image) and 0 <= base < len(image)
                        and image[control:control+2]==b'B1'):
                    result.setdefault(control,{}).setdefault(base,[]).append(dict(
                        function=fn['name'],instruction=call['instruction'],control_size=size,role='sample-table argument',
                        reason='The wrapper forwards the controls and wave address to their verified consumers.'))
    return result


def _fits(image, info, base, budget, check):
    """Validate every frame selector, not a statistical sample of high-entropy bytes."""
    for sample in info['samples']:
        start=base+sample['relative_offset'];end=start+sample['size']
        if start<base or end>len(image):return False
        if start<info['offset']+info['size'] and end>info['offset']:return False
        if sample['codec']=='N64 VADPCM':
            if any(image[start+sample['encoded_size']:end]):return False
            for at in range(start,start+sample['encoded_size'],9):
                if not budget[0]:return False
                budget[0]-=1
                if at%4096<9:check()
                if (image[at]&15)>=sample['predictors']:return False
        elif not info.get('corroborated'):return False
    return True


def _mixed_adpcm_evidence(image, info, base):
    """A large, varied ADPCM bank can identify the adjacent mixed-format table."""
    compressed = {(s['relative_offset'], s['encoded_size']) for s in info['samples']
                  if s['codec'] == 'N64 VADPCM'}
    if (len(compressed) < 32 or sum(size // 9 for _, size in compressed) < 4096
            or not any(s['codec'] != 'N64 VADPCM' for s in info['samples'])):
        return False
    frames = set()
    for offset, size in compressed:
        start = base + offset
        if start < base or start + size > len(image):
            return False
        for at in range(start, start + size, 9):
            frames.add(bytes(image[at:at+9]))
            if len(frames) >= 64:
                return True
    return False


def _candidates(image):
    for hit in re.finditer(rb'B1\x00[\x01-\x80]',image):
        offset=hit.start()
        if offset+8>len(image):continue
        count=int.from_bytes(image[offset+2:offset+4],'big')
        relocated=offset>=len(B1_WRAPPER) and image[offset-len(B1_WRAPPER):offset]==B1_WRAPPER
        first=int.from_bytes(image[offset+4:offset+8],'big')
        if relocated:first-=RELOCATED_BASE+len(B1_WRAPPER)
        if not 4+count*4<=first<=MAX_CONTROL or first%4 or offset+first+12>len(image):continue
        header=image[offset+first:offset+first+12]
        if header[2]!=int(relocated) or header[3] or not 1000<=int.from_bytes(header[4:8],'big')<=192000:continue
        yield offset,relocated


def _parallel_tables(image, candidates, check):
    """Find matching arrays of control starts, control ends, and wave starts."""
    controls = {offset for offset, relocated in candidates if not relocated}
    if len(controls) < 2:
        return {}
    references = {}
    limit = min(len(image), 0x100000)
    for offset in sorted(controls):
        marker = struct.pack('>I', offset)
        position = 0
        for _ in range(64):
            position = image.find(marker, position, limit)
            if position < 0:
                break
            check()
            start = position
            position += 4
            if start % 4 or start >= offset:
                continue
            words = min(3*MAX_CANDIDATES, (min(offset, limit) - start) // 4)
            values = struct.unpack_from(f'>{words}I', image, start)
            for count in range(2, min(MAX_CANDIDATES, words // 3) + 1):
                origins = values[:count]
                ends = values[count:count * 2]
                waves = values[count * 2:count * 3]
                if not (set(origins) <= controls and tuple(sorted(set(origins))) == origins
                        and ends == (*origins[1:], waves[0]) and origins[-1] < waves[0]
                        and tuple(sorted(set(waves))) == waves
                        and not any(base % 16 or base >= len(image) for base in waves)):
                    continue
                limits = (*waves[1:], len(image))
                for control, end, base, wave_end in zip(origins, ends, waves, limits):
                    references.setdefault(control, set()).add((end, base, wave_end))
    return {control: next(iter(spans)) for control, spans in references.items() if len(spans) == 1}


def _uv_tables(image, check):
    """Read a B1 control and wave table paired by their UV sound FORM."""
    tables = {}
    matches = re.finditer(rb'FORM.{4}UV(?:SX|MB)', image, re.S)
    for match in itertools.islice(matches, MAX_CANDIDATES):
        check()
        offset = match.start()
        end = offset+8+int.from_bytes(image[offset+4:offset+8], 'big')
        if offset%2 or not offset+12 <= end <= len(image):
            continue
        at = offset+12
        chunks = []
        for _ in range(32):
            if at+8 > end:
                break
            tag, size = struct.unpack_from('>4sI', image, at)
            start = at+8
            at = start+size
            if at > end:
                break
            if tag != b'PAD ':
                chunks.append((tag, start, at))
            if len(chunks) > 2:
                break
        if at == end and [tag for tag, *_ in chunks] == [b'.CTL', b'.TBL']:
            _, control, control_end = chunks[0]
            _, wave, wave_end = chunks[1]
            if image[control:control+2] == b'B1':
                tables[control] = control_end, wave, wave_end, image[offset+8:offset+12], offset
    return tables


def _offset_directory_tables(image, check):
    """Pair two control graphs with sample ranges from a checked asset directory."""
    from .offset_textures import catalogs

    result = {}
    for base, offsets, _ in catalogs(image, check):
        if len(offsets) <= 40:
            continue
        table, samples, end = (base+offsets[i] for i in (38, 39, 40))
        if not table < samples < end <= len(image) or samples-table < 20:
            continue
        values = []
        terminated = False
        for at in range(table, min(samples, table+256), 4):
            value = int.from_bytes(image[at:at+4], 'big')
            if value == 0xffffffff:
                terminated = True
                break
            if value > end-samples or values and value < values[-1]:
                break
            values.append(value)
        else:
            continue
        if (not terminated or len(values) < 4 or not 0 < values[0] < values[1] < values[2] < values[3]
                or image[samples:samples+2] != b'B1' or image[samples+values[1]:samples+values[1]+2] != b'B1'):
            continue
        for control, control_end, wave_at, wave_end in ((samples, samples+values[0], samples+values[0], samples+values[1]),
                (samples+values[1], samples+values[2], samples+values[2], samples+values[3])):
            result[control] = (control_end, wave_at, wave_end)
    return result


def _uncached_tables(image, info, check):
    """Pair controls and preceding samples from a repeated cartridge-address record."""
    control = info['offset']
    if not 0 <= control < 0x10000000:
        return None
    marker = struct.pack('>I', 0xb0000000 + control)
    found = set()
    at = 0
    for _ in range(64):
        at = image.find(marker, at)
        if at < 0:
            break
        check()
        start = at
        at += 4
        if start % 4 or start + 24 > len(image):
            continue
        first, end, wave, repeated, wave2, wave3 = struct.unpack_from('>6I', image, start)
        end -= 0xb0000000
        wave -= 0xb0000000
        if (first != repeated or wave2 != wave3 or wave2 != wave + 0xb0000000
                or not control + info['size'] <= end <= min(len(image), control + info['size'] + 16)
                or not 0 <= wave < control or wave % 8
                or any(s['relative_offset'] + s['size'] > control-wave for s in info['samples'])):
            continue
        found.add((end, wave, control))
    return next(iter(found)) if len(found) == 1 else None


def _following_sample_directory(image, info):
    """Validate a count and complete relative sample extents after a control graph."""
    at = info['offset'] + info['size']
    if at + 4 > len(image):
        return None
    count = int.from_bytes(image[at:at+4], 'big')
    end = at+4+4*(count+1)
    base = (end+15) & ~15
    if not 8 <= count <= 4096 or base > len(image) or any(image[end:base]):
        return None
    offsets = struct.unpack_from(f'>{count+1}I', image, at+4)
    if offsets[0] or any(a >= b for a, b in zip(offsets, offsets[1:])) or base+offsets[-1] > len(image):
        return None
    extents = set(zip(offsets, offsets[1:]))
    if not all((s['relative_offset'], s['relative_offset']+s['size']) in extents for s in info['samples']):
        return None
    return at, base, offsets


def _end_anchored_tables(info, boundaries):
    """Infer a dense sample table immediately before a verified data-file header."""
    samples = info['samples']
    ranges = sorted({(s['relative_offset'],s['relative_offset']+s['size']) for s in samples})
    if (len(ranges) < 32 or sum(s['codec'] == 'N64 VADPCM' for s in samples) < 32
            or ranges[0][0] != 0 or any(not 0 <= b[0]-a[1] <= 15 for a,b in zip(ranges,ranges[1:]))):
        return []
    size = (ranges[-1][1]+15) & ~15
    return [end-size for end in boundaries if end-size >= info['offset']+info['size'] and not (end-size)%16]


def _preceding_dense_table(image, info):
    """Propose a tightly packed ADPCM table ending at its control graph.

    Some games place the waves first. Treat this as an inference until a loader
    confirms it, and still require the normal complete frame validation.
    """
    samples = info['samples']
    ranges = sorted({(s['relative_offset'], s['relative_offset']+s['size']) for s in samples})
    if (len(ranges) < 16 or any(s['codec'] != 'N64 VADPCM' for s in samples)
            or ranges[0][0] != 0
            or any(not 0 <= b[0]-a[1] <= 7 for a,b in zip(ranges,ranges[1:]))):
        return []
    # A control can start on an eight-byte boundary, so the table's padding before it may be shorter
    # than sixteen bytes (a tank game's 2 MB table ends four bytes before its control).
    gaps = [(a[1],b[0]) for a,b in zip(ranges,ranges[1:])]
    for round_to in (16, 8):
        end = (ranges[-1][1]+round_to-1) & -round_to
        base = info['offset']-end
        if base >= 0 and not base % 16 and not any(
                any(image[base+a:base+b]) for a,b in [*gaps, (ranges[-1][1],end)]):
            return [base]
    return []


def _named_audio_records(image, candidates, check):
    """Pair adjacent named wave and control records with bounded payloads."""
    result = {}
    for offset, relocated in candidates:
        if relocated or offset < 24:
            continue
        start = offset - 24
        size, reserved = struct.unpack_from('>II', image, start)
        name = image[start+8:offset].split(b'\0', 1)[0]
        if (reserved or size < 24 or start+size > len(image) or not name.endswith(b'.ctl')
                or not re.fullmatch(rb'[A-Za-z0-9_-]+\.ctl', name)):
            continue
        try:
            info = bank(image, offset, check=check)
        except BankError:
            continue
        end = offset+info['size']
        if not 0 <= start+size-end <= 128 or any(image[end:start+size]):
            continue
        marker = name[:-4]+b'.tbl\0'
        pos = 0
        found = set()
        while True:
            pos = image.find(marker, pos, start)
            if pos < 0:
                break
            check()
            at = pos-8
            pos += len(marker)
            if at < 0:
                continue
            wave_size, zero = struct.unpack_from('>II', image, at)
            wave = at+24
            if (zero or wave_size < 24 or at+wave_size != start or wave > start
                    or any(s['relative_offset']+s['size'] > start-wave for s in info['samples'])):
                continue
            found.add((start+size, wave, start))
        if len(found) == 1:
            result[offset] = next(iter(found))
    return result


def _adjacent_control_records(image, candidates, check):
    """Pair consecutive cartridge records naming controls and following waves."""
    controls = {offset for offset, relocated in candidates if not relocated}
    valid = {}
    for offset in controls:
        try:
            info = bank(image, offset, check=check)
        except BankError:
            continue
        marker = struct.pack('>I', offset)
        at = 0
        for _ in range(64):
            at = image.find(marker, at, min(offset, 0x100000))
            if at < 0:
                break
            pos = at; at += 4
            if pos % 4 or pos+12 > len(image):
                continue
            _, end, wave = struct.unpack_from('>III', image, pos)
            gap = end-(offset+info['size'])
            if (wave != end or end % 16 or not 0 <= gap <= 32 or end > len(image)
                    or any(image[offset+info['size']:end])
                    or any(s['relative_offset']+s['size'] > len(image)-wave for s in info['samples'])):
                continue
            valid[pos] = (offset,end,wave)
    result = {}
    for pos,record in valid.items():
        # A lone numerical match is not enough evidence of a directory.
        if not any(p in valid and valid[p][0] != record[0] for p in (pos-12,pos+12)):
            continue
        control,end,wave = record
        result.setdefault(control,set()).add((end,wave,len(image)))
    return {control:next(iter(spans)) for control,spans in result.items() if len(spans) == 1}


def _file_relative_tables(image, candidates, check):
    """Recognize consecutive B1 files whose sample offsets include their controls."""
    offsets = {offset for offset, relocated in candidates if not relocated}
    parsed = {}
    def get(offset):
        if offset not in parsed:
            try:
                info = bank(image, offset, check=check)
                if any(s['codec'] != 'N64 VADPCM' for s in info['samples']):
                    info = None
            except BankError:
                info = None
            parsed[offset] = info
        return parsed[offset]
    validated = {}
    budget = [MAX_HEADER_CHECKS]
    def fits(offset):
        if offset not in validated:
            info = get(offset)
            validated[offset] = bool(info and _fits(image, info, offset, budget, check))
        return validated[offset]
    found = set()
    for offset in sorted(offsets):
        check()
        info = get(offset)
        if not info:
            continue
        end = offset + max(s['relative_offset'] + s['size'] for s in info['samples'])
        following = (end + 15) & ~15
        if (following in offsets and not any(image[end:following]) and get(following)
                and fits(offset) and fits(following)):
            found.update((offset, following))
    return found


def _interleaved_s1_tables(image, candidates, check):
    """Repeated controls, a complete MIDI directory, then their sample table."""
    from . import standard_midi

    found = {}
    for offset, relocated in candidates:
        if relocated:
            continue
        check()
        try:
            info = bank(image, offset, check=check)
        except BankError:
            continue
        end = offset + info['size']
        directory = end + 8
        if image[end:directory] != bytes(8) or image[directory:directory+2] != b'S1':
            continue
        if directory + 12 > len(image):
            continue
        count, relative, size = struct.unpack_from('>HII', image, directory+2)
        start = directory + relative
        if count != 1 or relative != 12 or not 22 < size <= 256*1024 or start+size > len(image):
            continue
        score = standard_midi.sequence(image[start:start+size])
        if not score or not any(event.status & 0xf0 == 0x90 and event.duration for event in score[1]):
            continue
        # Most tables start on the next eight-byte boundary; a 16 MB racing game's start where the MIDI file ends.
        aligned = (start + size + 7) & ~7
        info['corroborated'] = True
        if len(info['samples']) < 2:
            continue
        base = next((at for at in dict.fromkeys((aligned, start + size)) if not any(image[start+size:at])
                     and _fits(image, info, at, [MAX_HEADER_CHECKS], check)), None)
        if base is None:
            continue
        length = max(sample['relative_offset']+sample['size'] for sample in info['samples'])
        found[offset] = (end, base, base + length)
    # A repeated layout independently corroborates the sequence-to-wave boundary.
    return found if len(found) >= 2 else {}


def regions(image, *, context=None, check=lambda: None, progress=lambda _: None):
    context=context or {};tables=loader_tables(image,context,check=check);results=[];budget=[MAX_HEADER_CHECKS]
    uv_tables = _uv_tables(image, check)
    candidates=list(itertools.islice(_candidates(image),MAX_CANDIDATES))
    file_relative = _file_relative_tables(image, candidates, check)
    parallel = _parallel_tables(image, candidates, check)
    records = _adjacent_control_records(image, candidates, check)
    interleaved = _interleaved_s1_tables(image, candidates, check)
    named = _named_audio_records(image, candidates, check)
    directory = _offset_directory_tables(image, check)
    from .fat_textures import file_tables
    data_boundaries = [base for base, _, _, _, _ in file_tables(image, check)]
    copied = _copied_tables(image, context, check) if any(not relocated for _, relocated in candidates) else {}
    for number,(offset,relocated) in enumerate(candidates):
        check();progress(dict(phase='Recognizing audio banks',done=number,total=len(candidates)))
        sample_only = False
        try:
            info = bank(image, offset, relocated=relocated, check=check)
        except KeyMapError:
            if relocated:
                continue
            # Some sample banks leave MIDI key maps unset. Require validated
            # ADPCM adjacency, or a directory that bounds their sample table.
            try:
                info = bank(image, offset, sample_only=True, check=check)
            except BankError:
                continue
            if offset not in directory and any(sample['codec'] != 'N64 VADPCM' for sample in info['samples']):
                continue
            sample_only = True
        except BankError:
            continue
        matched = {base:[ref for ref in refs if ref['control_size'] >= info['size']]
                   for base,refs in copied.get(offset, {}).items()}
        matched = {base:refs for base,refs in matched.items() if refs}
        adjacent=(offset+info['size']+15)//16*16
        # An unnamed relocator call provides a wave address, but does not on
        # its own identify which bank supplied the controls. Require a nearby
        # control extent unless the copy analysis actually links both arguments.
        loader_refs = {base: refs for base, refs in tables.items()
                       if adjacent <= base <= adjacent+16
                       or not refs or any(not ref.get('adjacent_control') for ref in refs)}
        static_refs = loader_refs.copy()
        loader_refs.update(matched)
        sample_directory = _following_sample_directory(image, info) if not relocated else None
        partition = (named.get(offset) or parallel.get(offset) or directory.get(offset) or records.get(offset)
                     or interleaved.get(offset) or _uncached_tables(image, info, check))
        if sample_directory:
            _, base, offsets = sample_directory
            partition = (offset+info['size'], base, base+offsets[-1])
        anchored = _end_anchored_tables(info, data_boundaries)
        uv = uv_tables.get(offset) if not relocated else None
        preceding = []
        if uv:
            control_end, wave, wave_end, _, _ = uv
            if (offset+info['size'] > control_end
                    or any(s['relative_offset']+s['size'] > wave_end-wave for s in info['samples'])):
                continue
            bases = [wave]
        elif partition:
            control_end, wave, wave_end = partition
            if (offset + info['size'] > control_end
                    or any(s['relative_offset'] + s['size'] > wave_end - wave for s in info['samples'])):
                continue
            bases = [wave]
        elif relocated:
            # The wrapper relocates control pointers, while the sample offsets stay relative
            # to a separate, aligned table following the control graph.
            if min(sample['relative_offset'] for sample in info['samples']) != 0:
                continue
            for index,sample in enumerate(info['samples'],1):
                sample['label']=f'Sample {index}'
            info['offset']-=len(B1_WRAPPER)
            info['size']+=len(B1_WRAPPER)
            offset=info['offset']
            bases=[adjacent]
        elif sample_only:
            bases = [adjacent]
        else:
            preferred=sorted(loader_refs,key=lambda at:(at not in matched,at!=adjacent,at))[:MAX_TABLE_PROBES]
            # Some control graphs end on an eight-byte boundary. Keep both
            # possible starts and require a unique complete ADPCM validation.
            end = offset+info['size']
            aligned8 = (end+7)//8*8
            short = [aligned8] if aligned8 < adjacent and not any(image[end:aligned8]) else []
            # Padding can include an extra aligned block even when the graph
            # already ends on a 32-byte boundary. Probe a bounded zero prefix;
            # silent samples can also look like padding, so require one unique
            # fully checked table among every candidate.
            padding = [at for at in range(adjacent+16, min(len(image), adjacent+64)+1, 16)
                       if not any(image[adjacent:at])]
            preceding = _preceding_dense_table(image, info)
            # Controls can end in bytes their graph never names, with the table at the next 32-byte
            # boundary (a toy-car racer's two banks). Every selector of hundreds of frames must fit there.
            frames = sum(sample['encoded_size']//9 for sample in info['samples'] if sample['codec'] == 'N64 VADPCM')
            # A fighting game's control is followed by sixteen more bytes its graph never names, not all zero.
            unused_tail = [(end+31)//32*32, adjacent+16] if frames >= MIN_TAIL_FRAMES else []
            bases=list(dict.fromkeys([*preferred,*short,adjacent,*padding,*unused_tail,*anchored,*preceding,
                                      *([offset] if offset in file_relative else [])]))
        fits=[]
        for base in bases:
            info['corroborated']=(bool(uv or partition) or base in loader_refs or base in anchored
                                  or (base in (adjacent, (adjacent+31)//32*32)
                                      and _mixed_adpcm_evidence(image, info, base)))
            if _fits(image,info,base,budget,check):fits.append(base)
        if len(fits) > 1:
            # Zeros pass every selector: a run of fill past the controls is no rival to a table that sounds.
            sounding = [base for base in fits if any(
                any(image[base+s['relative_offset']:base+s['relative_offset']+s['size']]) for s in info['samples'])]
            fits = sounding or fits
        if len(fits)!=1:
            if sample_only:
                continue
            # The control graph is useful even when table placement is unresolved.
            results.append(dict(offset=offset,size=info['size'],kind='audio',label='N64 sound-bank controls',confidence='validated',
                                reason='B1 control graph, envelopes, key maps, sample extents and predictor books passed. Sample-table placement is unresolved; no sample bytes are classified.',
                                media='audio',audio_kind='unresolved bank',sample_count=len(info['samples']),samples=[],
                                preview_settings=dict(format='auto',source='rom',offset=offset)))
            continue
        base=fits[0];confidence='validated' if uv or partition or base in loader_refs else 'tentative'
        reason=(('Relocated B1 wrapper, control graph and every ADPCM frame selector passed. ' if relocated else
                 'B1 control graph and every ADPCM frame selector passed. ')+
                ('The UV sound FORM pairs the bounded control and wave chunks.' if uv else
                 'Adjacent named records pair bounded control and sample payloads.' if offset in named else
                 'A checked cartridge directory pairs bounded control and sample ranges.' if offset in directory else
                 'Consecutive cartridge records pair control extents with following sample tables.' if offset in records else
                 'Repeated complete MIDI directories separate the controls from validated sample tables.' if offset in interleaved else
                 'Repeated cartridge addresses pair the controls with the preceding sample table.' if partition and not sample_directory and offset not in parallel else
                 'The following offset directory bounds every sample in the control graph.' if sample_directory else
                 'Parallel cartridge tables pair bounded control ranges with sample-table starts.' if partition else
                 'The loader copies this control graph and passes its sample-table address to the B1 relocator.' if base in matched else
                 'A call to the B1 relocator supplies the sample-table base.' if base in static_refs else
                 'Dense samples end at a verified data-file boundary; table placement is inferred.' if base in anchored else
                 'A dense, zero-padded sample table ends at the control graph; table placement is inferred.' if base in preceding else
                 'Consecutive validated B1 files use offsets relative to their own starts; table placement is inferred.' if base == offset and offset in file_relative else
                 'Sample-table placement is inferred from adjacent aligned data; it is not confirmed by a named loader call.')+
                ' Static structure does not prove runtime use. Preview uses the bank nominal sample rate, without pitch, mixing or loop playback.')
        samples=[{**sample,'offset':base+sample['relative_offset']} for sample in info['samples']]
        common=dict(media='audio',audio_kind='sample bank',table_confidence=confidence,loader_refs=loader_refs.get(base,[]),table_offset=base)
        if partition and not uv:
            common['table_layout'] = ('sample-directory' if sample_directory else
                                      'named-records' if offset in named else
                                      'offset-directory' if offset in directory else 'interleaved-midi' if offset in interleaved else 'parallel')
        results.append(dict(offset=offset,size=info['size'],kind='audio',label='N64 sound-bank controls',confidence='validated',
                            reason=reason,preview_settings=dict(format='auto',source='rom',offset=offset),samples=samples,**common))
        seen=set()
        for sample in samples:
            key=sample['offset'],sample['size']
            if key in seen:continue
            seen.add(key)
            results.append(dict(offset=sample['offset'],size=sample['size'],kind='audio',label=sample['codec']+' sample',confidence=confidence,
                                reason=reason,preview_settings=dict(format='auto',source='rom',offset=sample['offset']),samples=[sample],**common))
    return results


def vadpcm(raw, coefficients, predictors, limit, *, check=lambda: None, bits=4):
    """Decode order-2 mono VADPCM using eight-sample vectors and signed Q11 books.

    Equations checked against vgmstream src/coding/vadpcm_decoder.c. This is a
    local preview, not a cycle-accurate audio microcode emulator.
    """
    if bits not in (2, 4):raise AssetError('The ADPCM frame width is unsupported.')
    frame_size = 1 + 2*bits
    if len(raw)%frame_size or len(coefficients)!=predictors*16:raise AssetError('The ADPCM frames or predictor book are incomplete.')
    midpoint = 1 << (bits-1)
    mask = 2*midpoint-1
    shifts = range(8-bits, -1, -bits)
    history=[0,0];out=[]
    for frame in range(min(len(raw)//frame_size,(limit+15)//16)):
        if frame%256==0:check()
        data=raw[frame*frame_size:(frame+1)*frame_size];shift=data[0]>>4;predictor=data[0]&15
        if predictor>=predictors:raise AssetError('An ADPCM frame selects a missing predictor.')
        book=coefficients[predictor*16:predictor*16+16]
        scale = 1 << (min(shift, 14) if bits == 2 else shift)
        codes = ((byte >> shift_by) & mask for byte in data[1:] for shift_by in shifts)
        residuals = [(code if code < midpoint else code-2*midpoint)*scale for code in codes]
        for group in (residuals[:8],residuals[8:]):
            decoded=[]
            for i in range(8):
                value=(group[i]<<11)+book[i]*history[0]+book[8+i]*history[1]
                value+=sum(book[8+k]*group[i-1-k] for k in range(i))
                decoded.append(max(-32768,min(32767,value>>11)))
            history=decoded[-2:];out.extend(decoded)
    return struct.pack('<'+str(min(limit,len(out)))+'h',*out[:limit])


def preview(image, asset, selection, *, book_image=None):
    if not asset.get('samples'):raise AssetError('The bank descriptors are valid, but sample-table placement is unresolved. Reimport with loader symbols or record the table evidence before previewing.')
    index=integer(selection.get('sample',0),'Sample',0,len(asset['samples'])-1);sample=asset['samples'][index]
    offset=sample['offset'];length=sample['size'];rate=sample['rate']
    if not 0<=offset<offset+length<=len(image):raise AssetError('The detected sample exceeds the current image. Refresh ROM Explorer.')
    limit=min(sample['samples'],rate*MAX_SECONDS,(MAX_BYTES-44)//2)
    raw=image[offset:offset+sample.get('encoded_size',length)]
    if sample['codec'] == 'Acclaim DEAN':
        from . import dean_audio
        return dean_audio.render_clip(image, sample['dean_codebooks'], raw, rate, sample['dean_frames'],
                                      dict(source='rom', format='auto', offset=asset['offset'], sample=index))
    if sample['codec'] == 'EA-XA':
        from . import ea_xa
        pcm = ea_xa.decode(raw, limit)
    elif sample['codec'] in ('N64 VADPCM', 'N64 VADPCM (2-bit)'):
        books=image if book_image is None else book_image
        at=sample['book_offset'];count=sample['predictors']*16
        if not 0<=at<at+count*2<=len(books):raise AssetError('The ADPCM predictor book exceeds the current image.')
        coefficients=struct.unpack_from('>'+str(count)+'h',books,at)
        pcm=vadpcm(raw,coefficients,sample['predictors'],limit,bits=sample.get('bits',4))
    else:pcm=b''.join(raw[i:i+2][::-1] for i in range(0,limit*2,2))
    output=io.BytesIO()
    with wave.open(output,'wb') as stream:stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(rate);stream.writeframes(pcm)
    return dict(media='audio',mime='audio/wav',data_url='data:audio/wav;base64,'+base64.b64encode(output.getvalue()).decode(),
                details=dict(format=sample['codec'],sample=index,rate=rate,channels=1,seconds=round(limit/rate,3),
                             original_samples=sample['samples'],truncated=limit<sample['samples'],note=asset['reason']),
                settings=dict(source='rom',format='auto',offset=asset['offset'],sample=index))
