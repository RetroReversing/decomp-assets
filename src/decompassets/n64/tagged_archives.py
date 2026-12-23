"""Two containers a block-puzzle game keeps nearly all of its cartridge in, each proved by where its files land.

- An offset archive: a big-endian halfword count, then that many words, offsets from the count itself. The first is
  the first member's place, right after the table (2 + 4 × count), and the last is the archive's end. A repeated
  offset is an empty slot. Every member starts with a tag and its expanded length: `H2OS` for compressed data,
  `H2ON` for data stored as it is (so its length is the member's, less the eight-byte header and a pad byte).
- A record directory: a count and a data length, then 16-byte records of (type, packed flag, stored size, expanded
  size, offset). Offsets count from the first 16-byte boundary after the table; each file starts where the one before
  ends, give or take alignment zeros, and the last one ends at the data length. A file whose flag is clear is stored
  as it is.

Both compress with LZO1X (the game's decompressor is the stock one), and a member must expand to exactly its stated
length, with at most one pad byte after the end marker. Among what expands:

- A picture: halfwords width, height, format (0 RGBA5551, 2 IA8, 3 CI8) and zero, then the pixels.
- A 512-byte palette for a CI8 picture: the member after it, or else the one 256 slots on.
- Songs, sound effects and the samples they play (`tagged_songs`). A sample has no header of its own: an archive is the
  sample archive when every instrument of every song finds, in the slot it names, exactly the bytes its length needs.
- A record file that is a texture: halfwords-and-bytes (width as a word, height, flags, mip levels less one), then the
  offsets of a display list (16) and of the RGBA5551 mip chain. The chain is in the order the texture memory loads it
  without swapping (dxt 0), so odd rows have the two words of every 64 bits exchanged.
"""
from __future__ import annotations

import base64
import collections
import struct
import sys
from array import array

from .. import formats, lzo1x
from . import borg_dcm_render, tagged_songs

LAYOUT = 'tagged-archive'
_TAGS = (b'H2OS', b'H2ON')
_MEMBERS = 4
_RECORDS = 8
_PALETTE = 512
_PALETTE_STRIDE = 256
_SAMPLES = 4
# The rate of a sample no note names.
_RATE = 22050
_PICTURE_FORMATS = {0: ('rgba5551-be', 2), 2: ('ia8', 1), 3: ('ci8', 1)}


def _row(offset, size, kind, label, confidence, reason, **extra):
    return dict(offset=offset, size=size, kind=kind, layout=LAYOUT, label=label, confidence=confidence, reason=reason,
                **extra)


def expand(stream, expanded):
    """The `expanded` bytes an LZO1X stream holds, with no more than a pad byte after it, or None."""
    try:
        data, used = lzo1x.unpack(stream, expanded)
    except ValueError:
        return None
    return data if len(data) == expanded and len(stream)-used <= 1 else None


def _body(image, source):
    """The expanded bytes of one member, where `source` is (offset, size, expanded, packed)."""
    offset, size, expanded, packed = source
    if not 0 <= offset <= offset+size <= len(image) or expanded > formats.MAX_BYTES:
        return None
    if packed:
        return expand(image[offset:offset+size], expanded)
    return bytes(image[offset:offset+expanded]) if expanded <= size else None


def picture(body):
    """(width, height, format) of a headed picture that fills `body` exactly, or None."""
    if len(body) < 8:
        return None
    width, height, code, zero = struct.unpack_from('>4H', body)
    if (zero or code not in _PICTURE_FORMATS or not 0 < width <= formats.MAX_DIMENSION
            or not 0 < height <= formats.MAX_DIMENSION or len(body) != 8+width*height*_PICTURE_FORMATS[code][1]):
        return None
    return width, height, _PICTURE_FORMATS[code][0]


def texture(body):
    """(width, height, pixel offset) of a record file that is a mipmapped RGBA5551 texture, or None."""
    if len(body) < 24:
        return None
    width, height, levels, display_list, pixels = struct.unpack_from('>IHxBII', body)
    levels += 1
    if (display_list != 16 or not display_list < pixels < len(body) or pixels % 8 or levels > 8
            or not 4 <= width <= 1024 or width % 4 or not 0 < height <= 1024
            or len(body)-pixels != 2*sum((width >> n)*(height >> n) for n in range(levels))):
        return None
    return width, height, pixels


def _base_level(body, width, height, start):
    """The first mip level, its odd rows put back in order."""
    pixels = bytearray(body[start:start+width*height*2])
    stride = width*2
    for row in range(1, height, 2):
        for at in range(row*stride, (row+1)*stride, 8):
            pixels[at:at+8] = pixels[at+4:at+8]+pixels[at:at+4]
    return bytes(pixels)


def archive(image, at):
    """(offset from `at`, size, tag, expanded size) of each slot of the offset archive at `at`, or None."""
    if at+6 > len(image):
        return None
    count, first = struct.unpack_from('>HI', image, at)
    if count <= _MEMBERS or first != 2+4*count or at+first > len(image):
        return None
    offsets = struct.unpack_from(f'>{count}I', image, at+2)
    if at+offsets[-1] > len(image) or any(b < a for a, b in zip(offsets, offsets[1:])):
        return None
    slots, members = [], 0
    for offset, following in zip(offsets, offsets[1:]):
        size = following-offset
        if not size:
            slots.append((offset, 0, b'', 0))
            continue
        tag = image[at+offset:at+offset+4]
        if size < 8 or tag not in _TAGS:
            return None
        expanded = int.from_bytes(image[at+offset+4:at+offset+8], 'big')
        if tag == b'H2ON' and size-8-expanded not in (0, 1):
            return None
        slots.append((offset, size, tag, expanded))
        members += 1
    return slots if members >= _MEMBERS else None


def _preview(at, size, kind, label, reason, source, width, height, **extra):
    return _row(at, size, kind, label, 'validated', reason, width=width, height=height, frames=1,
                member=source, preview_settings=dict(source='rom', format='auto', offset=at, width=width,
                                                     height=height, frame=0), **extra)


def _members(image, at, slots, check):
    """(member sources, expanded bodies) of an archive, one of each for every slot."""
    sources, bodies = [], []
    for offset, size, tag, expanded in slots:
        check()
        packed = tag == b'H2OS'
        source = (at+offset+8, size-8, expanded, packed) if size else None
        sources.append(source)
        bodies.append(_body(image, source) if source else None)
    return sources, bodies


def _songs(found, check):
    """The songs among every archive's members, and the sample archive they agree on.

    Returns ({(archive, slot): (song, milliseconds, notes)}, sample archive or None, {slot: (bits, loop, rate)}).
    """
    songs, rates = {}, collections.defaultdict(collections.Counter)
    for at, _, _, bodies in found:
        for number, body in enumerate(bodies):
            if body is None or not (song := tagged_songs.song(body)):
                continue
            check()
            try:
                events, milliseconds = tagged_songs.events(song)
            except ValueError:
                continue
            playing = {}
            for event in events:
                if event.pitch is not None:
                    playing[event.channel] = event.pitch
                if event.start and playing.get(event.channel):
                    rates[song.instruments[event.instrument].sample][playing[event.channel]] += 1
            songs[at, number] = song, milliseconds, sum(event.start for event in events)
    wanted = {}
    for song, _, _ in songs.values():
        for instrument in song.instruments:
            wanted.setdefault(instrument.sample, set()).add(instrument)
    if len(wanted) < _SAMPLES or any(len({item.size for item in items}) != 1 for items in wanted.values()):
        return songs, None, {}
    for at, slots, _, _ in found:
        if all(number < len(slots) and slots[number][1] and slots[number][3] == next(iter(items)).size
               for number, items in wanted.items()):
            samples = {}
            for number, items in wanted.items():
                first = min(items, key=lambda item: (item.flags, item.loop_start, item.loop_end))
                loop = (first.loop_start, first.loop_end) if first.flags & tagged_songs.LOOPED else None
                rate = rates[number].most_common(1)[0][0] if rates[number] else _RATE
                samples[number] = (16 if first.flags & tagged_songs.SIXTEEN_BIT else 8, loop,
                                   min(max(rate, 1000), 192000))
            return songs, at, samples
    return songs, None, {}


def _audio(start, size, kind, label, reason, sample, **extra):
    return _row(start, size, kind, label, 'validated', reason, media='audio',
                audio_kind='indexed sample directory', samples=[dict(offset=start, size=size, **sample)],
                preview_settings=dict(source='rom', format='auto', offset=start), **extra)


def _member_rows(image, at, slots, sources, bodies, songs, sample_sources, samples):
    pictures = [picture(body) if body is not None else None for body in bodies]

    def palette(number):
        if 0 <= number < len(slots) and bodies[number] is not None and len(bodies[number]) == _PALETTE:
            return number if not pictures[number] else None
        return None

    colours = [next((found for n in (number+1, number+_PALETTE_STRIDE) if (found := palette(n)) is not None), None)
               if found_picture and found_picture[2] == 'ci8' else None
               for number, found_picture in enumerate(pictures)]
    used = set(colours)
    for number, (offset, size, tag, expanded) in enumerate(slots):
        if not size:
            continue
        packed = tag == b'H2OS'
        start = at+offset
        name = f'Archive file {number}'
        note = 'compressed, ' if packed else ''
        how = ('The archive table gives its extent and it begins with the tag.'
               + (' It expands with LZO1X to exactly its stated length.' if packed and bodies[number] is not None
                  else ' It does not expand to its stated length.' if packed else ''))
        if number in samples:
            bits, loop, rate = samples[number]
            frames = expanded*8//bits
            looped = f' It loops from sample {loop[0]:,} to {loop[1]:,}.' if loop else ''
            yield _audio(start, size, 'audio', f'{name} ({note}{bits}-bit sample)',
                         how+' Every song that plays it gives exactly its length.'+looped,
                         dict(rate=rate, samples=frames, codec=f'H2O PCM{bits}', preview_available=True),
                         member=sources[number], view='sample', bits=bits, rate=rate, expanded_size=expanded)
        elif (at, number) in songs and sample_sources:
            song, milliseconds, notes = songs[at, number]
            title = 'song' if song.packed else 'sound effect'
            used = sorted({instrument.sample for instrument in song.instruments})
            yield _audio(start, size, 'music sequence', f'{name} ({note}{title})',
                         how+' Its instruments match the sample archive and its commands fill whole ticks.',
                         dict(codec='H2O sequence', preview_available=bool(notes)), member=sources[number],
                         view='song', channels=song.channels, instruments=len(song.instruments), voice_starts=notes,
                         milliseconds=milliseconds, expanded_size=expanded,
                         song_samples=[[slot, *sample_sources[slot]] for slot in used])
        elif (found := pictures[number]) and (found[2] != 'ci8' or colours[number] is not None):
            width, height, code = found
            palette_source = sources[colours[number]] if colours[number] is not None else None
            yield _preview(start, size, 'image', f'{name} ({note}{width}×{height} {code.split("-")[0].upper()} image)',
                           how+' Its header gives the size and format of exactly these pixels.', sources[number],
                           width, height, view='picture', format=code, palettes=1 if palette_source else 0,
                           palette_member=palette_source, expanded_size=expanded)
        elif number in used:
            yield _preview(start, size, 'palette', f'{name} ({note}256-colour palette)',
                           how+' It is the palette of an indexed image in the same archive.', sources[number],
                           16, 16, view='palette', palettes=1, expanded_size=expanded)
        else:
            yield _row(start, size, 'compressed' if packed else 'archive file',
                       f'{name} ({note}{tag.decode()})', 'validated', how, expanded_size=expanded)


def _archive_regions(image, check):
    end, found = 0, []
    for at in range(0, len(image)-16, 16):
        if not at % 0x100000:
            check()
        # Cheap rejection first: the first offset is the size of the table the count describes.
        if at < end or int.from_bytes(image[at+2:at+6], 'big') != 2+4*int.from_bytes(image[at:at+2], 'big'):
            continue
        if not (slots := archive(image, at)):
            continue
        found.append((at, slots, *_members(image, at, slots, check)))
        end = at+slots[-1][0]+slots[-1][1]
    songs, sample_archive, samples = _songs(found, check)
    for at, slots, sources, bodies in found:
        check()
        count = len(slots)+1
        yield _row(at, 2+4*count, 'data', f'Archive offset table ({len(slots):,} slots)', 'validated',
                   'Its offsets rise from the end of the table and every member begins with a container tag.')
        sample_sources = next((theirs for where, _, theirs, _ in found if where == sample_archive), None)
        yield from _member_rows(image, at, slots, sources, bodies, songs, sample_sources,
                                samples if at == sample_archive else {})


def records(image, at):
    """(data start, records) of the record directory at `at`, or None. A record is (type, flag, stored,
    expanded, offset from the data start)."""
    if at+24 > len(image):
        return None
    count, length = struct.unpack_from('>II', image, at)
    table_end = at+8+16*count
    start = (table_end+15)//16*16
    if not _RECORDS <= count <= 0x10000 or not length or start+length > len(image):
        return None
    entries, end = [], 0
    for position in range(at+8, table_end, 16):
        kind, flag, stored, expanded, offset = struct.unpack_from('>HHIII', image, position)
        if (not 0 < kind < 64 or flag > 1 or not 0 < stored <= expanded+64 or (not flag and stored != expanded)
                or not end <= offset < end+16 or any(image[start+end:start+offset])):
            return None
        entries.append((kind, flag, stored, expanded, offset))
        end = offset+stored
    return (start, entries) if entries[0][4] == 0 and 0 <= length-end < 16 else None


def _record_regions(image, check):
    end = 0
    for at in range(0, len(image)-24, 8):
        if not at % 0x100000:
            check()
        # Cheap rejection first: the first record has a small type, a flag of 0 or 1 and offset 0.
        if at < end or image[at+8] or image[at+10] or image[at+11] > 1 or image[at+20:at+24] != bytes(4):
            continue
        if not (found := records(image, at)):
            continue
        start, entries = found
        yield _row(at, 8+16*len(entries), 'data', f'Record directory ({len(entries):,} files)', 'validated',
                   'Its files follow one another from the end of the table and fill the stated data length.')
        for number, (kind, flag, stored, expanded, offset) in enumerate(entries):
            check()
            packed = bool(flag) and stored < expanded
            source = (start+offset, stored, expanded, packed)
            body = _body(image, source)
            name = f'Directory file {number} (type {kind}{", compressed" if packed else ""})'
            how = 'A directory record gives its place and stored size.'
            if packed:
                how += (' It expands with LZO1X to exactly its stated length.' if body is not None
                        else ' It does not expand to its stated length.')
            if body is not None and (found_texture := texture(body)):
                width, height, _ = found_texture
                yield _preview(start+offset, stored, 'image',
                               f'{name}: {width}×{height} texture', how+' Its header and mip chain fill it exactly.',
                               source, width, height, view='texture', palettes=0, expanded_size=expanded)
                continue
            yield _row(start+offset, stored, 'compressed' if packed else 'archive file', name, 'validated', how,
                       expanded_size=expanded)
        end = start+entries[-1][4]+entries[-1][2]


def regions(image, *, check=lambda: None):
    return [*_archive_regions(image, check), *_record_regions(image, check)]


def _pcm16(body, bits):
    """A sample as the game holds it: signed 16-bit, in this computer's byte order."""
    if bits == 8:
        return array('h', ((value-256 if value >= 128 else value)*256 for value in body))
    pcm = array('h')
    pcm.frombytes(body[:len(body) & ~1])
    if sys.byteorder == 'big':
        pcm.byteswap()
    return pcm


def _wav(asset, payload, details):
    return dict(media='audio', mime='audio/wav', details=details,
                data_url='data:audio/wav;base64,'+base64.b64encode(payload).decode(),
                settings=asset['preview_settings'])


def _sample(image, asset):
    body = _body(image, asset['member'])
    if body is None:
        raise formats.AssetError('The sound sample changed. Scan ROM Explorer again.')
    width, rate = asset['bits']//8, asset['rate']
    frames = len(body)//width
    count = min(frames, formats.MAX_SECONDS*rate, (formats.MAX_BYTES-44)//width)
    data = body[:count*width]
    if width == 1:
        data = bytes(value ^ 128 for value in data)
    payload, details = formats.pcm(data, dict(format='pcm-u8' if width == 1 else 'pcm-s16le', rate=rate,
                                              length=len(data)))
    details.update(format=f'H2O PCM{asset["bits"]}', truncated=count < frames, original_samples=frames,
                   note='Mono sample, played once at the rate the songs most often give it.')
    return _wav(asset, payload, details)


def _song(image, asset):
    body = _body(image, asset['member'])
    song = tagged_songs.song(body) if body is not None else None
    if song is None:
        raise formats.AssetError('The song changed. Scan ROM Explorer again.')
    bodies = {slot: _body(image, source) for slot, *source in asset['song_samples']}
    instruments, samples = [], {}
    for item in song.instruments:
        if bodies.get(item.sample) is None or len(bodies[item.sample]) != item.size:
            raise formats.AssetError('A sound sample of the song changed. Scan ROM Explorer again.')
        samples[item.sample] = _pcm16(bodies[item.sample], 16 if item.flags & tagged_songs.SIXTEEN_BIT else 8)
        looped = item.flags & tagged_songs.LOOPED
        instruments.append((item.sample, item.loop_start, item.loop_end, 255 if looped else 0))
    try:
        events, milliseconds = tagged_songs.events(song, until=formats.MAX_SECONDS*1000)
    except ValueError as error:
        raise formats.AssetError(str(error)) from None
    pcm, stats = borg_dcm_render.render(instruments, events, samples)
    payload, details = formats.pcm(pcm, dict(format='pcm-s16le', channels=2, rate=borg_dcm_render.RATE,
                                             length=len(pcm)))
    details.update(stats, format='H2O sequence', truncated=asset['milliseconds'] > formats.MAX_SECONDS*1000,
                   note='One pass with the original samples, at most 30 seconds. The game\'s mixer can differ.')
    return _wav(asset, payload, details)


def preview(image, asset, selection):
    """A picture, palette, texture, sample or song `regions` found, read again from the image."""
    view = asset.get('view')
    if view == 'sample':
        return _sample(image, asset)
    if view == 'song':
        if 'sample' in selection:
            formats.integer(selection['sample'], 'Sequence', 0, 0)
            return _song(image, asset)
        return dict(media='metadata', title=asset['label'],
                    fields={'Channels': asset['channels'], 'Instruments': asset['instruments'],
                            'Notes': asset['voice_starts'], 'Length (ms)': asset['milliseconds']},
                    settings=asset['preview_settings'])
    body = _body(image, asset['member'])
    options = None
    if body is not None and view == 'picture' and (found := picture(body)):
        width, height, code = found
        data = body[8:]
        options = dict(format=code, offset=0, width=width, height=height)
        if code == 'ci8':
            colours = _body(image, asset['palette_member']) if asset.get('palette_member') else None
            if colours is None or len(colours) != _PALETTE:
                raise formats.AssetError('The image palette changed. Scan ROM Explorer again.')
            data += colours
            options.update(palette_offset=len(data)-_PALETTE, palette_format='rgba5551-be')
    elif body is not None and view == 'palette' and len(body) == _PALETTE:
        data, options = body, dict(format='palette-rgba5551', offset=0, width=16, height=16)
    elif body is not None and view == 'texture' and (found := texture(body)):
        width, height, start = found
        data = _base_level(body, width, height, start)
        options = dict(format='rgba5551-be', offset=0, width=width, height=height)
    if options is None:
        raise formats.AssetError('The archive file changed. Scan ROM Explorer again.')
    result = formats.preview(data, options)
    result['settings'] = asset['preview_settings']
    result['details']['note'] = asset['reason']
    return result
