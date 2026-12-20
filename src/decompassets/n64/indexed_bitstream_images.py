"""Indexed resource images backed by a complete captured decoded image."""
import hashlib
import re
import struct

from .. import formats

LAYOUT = 'indexed-bitstream-image'
_MAX_OUTPUT = 8 * 1024 * 1024


def unpack(data, size, *, used=False):
    """Decode a bounded MSB-first literal and sliding-window bitstream.

    With used, return (decoded bytes, bytes of data the stream took) instead: a stream has no length of its own.
    """
    if not 0 < size <= _MAX_OUTPUT:
        return None
    pos = 0
    def bits(count):
        nonlocal pos
        if pos+count > len(data)*8:
            raise ValueError
        value = 0
        for _ in range(count):
            value = (value << 1) | (data[pos//8] >> (7-pos % 8) & 1)
            pos += 1
        return value
    try:
        distance_bits, length_bits = bits(8), bits(8)
        if not 1 <= distance_bits <= 24 or length_bits > 16:
            return None
        minimum = (distance_bits+length_bits+1)//9+1
        out = bytearray()
        while True:
            if bits(1):
                if len(out) >= size:
                    return None
                out.append(bits(8))
            else:
                distance = bits(distance_bits)
                if not distance:
                    if len(out) != size:
                        return None
                    return (bytes(out), (pos+7)//8) if used else bytes(out)
                count = bits(length_bits)+minimum
                if distance > len(out) or len(out)+count > size:
                    return None
                for _ in range(count):
                    out.append(out[-distance])
    except ValueError:
        return None


def directories(image, check=lambda: None):
    """Find a complete root directory whose first data follows its index."""
    pos = 0
    while (root := image.find(b'ROOT\0', pos)) >= 0:
        pos = root+5
        base = root-4
        if base < 0 or base % 4 or root+16 > len(image):
            continue
        count = int.from_bytes(image[base:root], 'big')
        end = base+4+28*count
        if not 2 <= count <= 4096 or end > len(image):
            continue
        files = []
        for i in range(count):
            if not i % 128:
                check()
            at = root+28*i
            rawname = image[at:at+19]
            name = rawname.split(b'\0', 1)[0]
            kind = image[at+19]
            offset, size = struct.unpack_from('>II', image, at+20)
            if ((not name and kind != 3) or any(c < 32 or c > 126 for c in name) or kind not in (0, 1, 2, 3)
                    or kind in (1, 2) and (not size or size > _MAX_OUTPUT or base+offset >= len(image))):
                break
            if kind in (1, 2):
                if offset < 4+28*count:
                    break
                files.append((name.decode('ascii'), kind, offset, size))
        else:
            files.sort(key=lambda item: item[2])
            if len(files) >= 2 and files[0][2] == 4+28*count:
                yield base, files


FILE_DIRECTORY = 'indexed-file-directory'
PACKED_BLOCK = 'indexed-packed-block'
DECODED_FILES = 4  # the smallest packed files decoded in full; the rest are checked by their codec header
_ROW = 28
_TEXT = frozenset(range(32, 127)) | {9, 10, 13}
_BLOCK = re.compile(rb'\0[\0-\x7f]..\0[\0-\x7f]..[\x08-\x18][\x00-\x10]', re.S)


def _paths(image, base, count):
    """Each file's path by its offset: a folder row (kind 0) gives its first child's index, and a kind-3 row ends a list."""
    paths, seen, pending = {}, set(), [(0, '')]
    while pending:
        index, folder = pending.pop()
        for i in range(index, count):
            at = base+4+_ROW*i
            name = image[at:at+19].split(b'\0', 1)[0].decode('ascii')
            kind, child = image[at+19], int.from_bytes(image[at+20:at+24], 'big')
            if kind == 3 or i in seen:
                break
            seen.add(i)
            if kind in (1, 2):
                paths[child] = folder+name
            elif kind == 0 and i < child < count:
                pending.append((child, '' if name == 'ROOT' and not folder else folder+name+'/'))
    return paths


def files(image, *, check=lambda: None):
    """Each ROOT file directory's table, and a region for every file it lists.

    A 16 MB N64 racing game keeps 1,658 files this way, 12.6 MB of its 16, of which the scan named only the models and
    the two images it could decode: the rest were unknown bytes. The table proves itself: every raw file's size is the
    gap to the next file, and the smallest packed files decode to exactly their listed sizes.
    """
    found = []
    for base, listed in directories(image, check):
        count = (listed[0][2]-4)//_ROW
        rows = sorted((offset, name, kind, size) for name, kind, offset, size in listed)
        ends = [following[0] for following in rows[1:]]
        last_offset, _, last_kind, last_size = rows[-1]
        if last_kind == 1:
            ends.append(last_offset+last_size)
        elif (decoded := unpack(image[base+last_offset:base+last_offset+_MAX_OUTPUT], last_size, used=True)):
            ends.append(last_offset+decoded[1])
        else:
            ends.append(None)
        packed = [(row, end) for row, end in zip(rows, ends) if row[2] == 2 and end is not None]
        if (any(end is not None and kind == 1 and end-offset != size for (offset, _, kind, size), end in zip(rows, ends))
                or any(not 1 <= image[base+offset] <= 24 or image[base+offset+1] > 16 for (offset, *_), _ in packed)
                or any(unpack(image[base+offset:base+end], size) is None
                       for (offset, _, _, size), end in sorted(packed, key=lambda item: item[0][3])[:DECODED_FILES])):
            continue
        paths = _paths(image, base, count)
        found.append(dict(offset=base, size=4+_ROW*count, kind='pointer table', media='metadata', confidence='validated',
                          layout=FILE_DIRECTORY, label='Resource file directory', files=len(rows),
                          stored_bytes=sum(end-offset for (offset, *_), end in zip(rows, ends) if end is not None),
                          expanded_bytes=sum(row[3] for row in rows),
                          reason=f'{count} rows of names, folders and files: every raw file is as long as the gap to '
                                 'the next file, and the smallest packed files decode to their listed sizes.',
                          preview_settings=dict(format='auto', source='rom', offset=base)))
        for (offset, name, kind, size), end in zip(rows, ends):
            check()
            if end is None:
                continue
            data = image[base+offset:base+end]
            text = kind == 1 and data and all(byte in _TEXT for byte in data)
            # No preview of their own: a model or image decoded from the same file keeps its label and preview.
            found.append(dict(offset=base+offset, size=end-offset, label=name, archive_path=paths.get(offset, name),
                              kind='compressed' if kind == 2 else 'strings' if text else 'data', expanded_size=size,
                              confidence='validated', member_storage='packed' if kind == 2 else 'stored',
                              reason=f'Listed in the resource file directory at {base:#x}: '
                                     + (f'packed, {size:,} bytes when decoded.' if kind == 2 else f'stored, {size:,} bytes.')))
    return found


def packed_blocks(image, *, check=lambda: None):
    """Streams in this codec behind a header of their decoded size and their size in memory.

    The same 16 MB racing game keeps two program overlays (175 and 682 KB) this way after its file directory: its loader
    reads both words, decodes the stream and clears the rest of the memory size. Only a stream that decodes to exactly
    the first word counts.
    """
    found = []
    for match in _BLOCK.finditer(image):
        offset = match.start()
        if offset % 4:
            continue
        expanded, memory = struct.unpack_from('>II', image, offset)
        if not 4096 <= expanded <= memory <= _MAX_OUTPUT:
            continue
        check()
        decoded = unpack(image[offset+8:offset+8+expanded+expanded//8+64], expanded, used=True)
        if decoded is None:
            continue
        size = 8+(decoded[1]+3)//4*4
        found.append(dict(offset=offset, size=size, kind='compressed', layout=PACKED_BLOCK, label='Packed block',
                          confidence='validated', expanded_size=expanded, memory_size=memory,
                          reason=f'Its decoded size ({expanded:,} bytes) and memory size ({memory:,} bytes), then a stream '
                                 'that decodes to exactly that size. Memory beyond the decoded bytes is what a program '
                                 'overlay clears for its zeroed data.',
                          preview_settings=dict(format='auto', source='rom', offset=offset)))
    return found


def directory_preview(asset):
    if asset['layout'] == PACKED_BLOCK:
        return dict(media='metadata', title=asset['label'],
                    fields={'Decoded bytes': asset['expanded_size'], 'Memory bytes': asset['memory_size'],
                            'Stored bytes': asset['size']},
                    note=asset['reason'], settings=asset['preview_settings'])
    return dict(media='metadata', title=asset['label'],
                fields={'Files': asset['files'], 'Stored bytes': asset['stored_bytes'],
                        'Unpacked bytes': asset['expanded_bytes']},
                note=asset['reason'], settings=asset['preview_settings'])


def palette(data):
    """Convert a complete 256-entry RIFF palette to RGBA5551."""
    if (len(data) < 1048 or data[:4] != b'RIFF' or data[8:16] != b'PAL data'
            or int.from_bytes(data[16:20], 'little') < 1028
            or int.from_bytes(data[20:22], 'little') != 0x300
            or int.from_bytes(data[22:24], 'little') != 256):
        return None
    return b''.join((((data[i] >> 3) << 11) | ((data[i+1] >> 3) << 6)
                     | ((data[i+2] >> 3) << 1) | 1).to_bytes(2, 'big')
                    for i in range(24, 1048, 4))


def regions(image, snapshots, *, check=lambda: None, require_capture=True):
    """Require a full decoded frame uniquely present in captured memory."""
    snapshots = list(snapshots)
    if require_capture and not snapshots:
        return []
    result = []
    for base, files in directories(image, check):
        for i, (name, kind, offset, size) in enumerate(files[:-1]):
            check()
            if kind != 2 or size != 320*240 or not name.lower().endswith('.pic'):
                continue
            end = files[i+1][2]
            if end <= offset or end-offset > _MAX_OUTPUT:
                continue
            raw = unpack(image[base+offset:base+end], size)
            if raw is None:
                continue
            captured = any((at := ram.find(raw)) >= 0 and ram.find(raw, at+1) < 0 for ram in snapshots)
            if require_capture and not captured:
                continue
            stem = name[:-4].lower()
            matches = [(other, extent) for other, typ, extent, length in files
                       if typ == 1 and other.lower() == stem+'.pal' and length == 1052]
            if len(matches) != 1:
                continue
            palette_start = base+matches[0][1]
            paldata = image[palette_start:palette_start+1052]
            if palette(paldata) is None:
                continue
            start, packed = base+offset, end-offset
            result.append(dict(offset=start, size=packed, kind='image', layout=LAYOUT,
                               label='Captured indexed resource image' if captured else 'Indexed resource image',
                               confidence='inferred', width=320, height=240,
                               palette_offset=palette_start, palette_size=1052,
                               digest=hashlib.sha256(image[start:start+packed]).hexdigest(),
                               palette_digest=hashlib.sha256(paldata).hexdigest(),
                               preview_settings=dict(source='rom', format='auto', offset=start, width=320, height=240),
                               reason=('The complete decoded image occurs uniquely in captured RAM. Dimensions and the paired directory palette are inferred.'
                                       if captured else 'The complete indexed resource and same-named palette are valid. Dimensions are inferred from the decoded size.')))
    return result


def preview(image, asset, selection):
    start, size = asset['offset'], asset['size']
    palstart, palsize = asset['palette_offset'], asset['palette_size']
    if (not 0 <= start <= len(image)-size or not 0 <= palstart <= len(image)-palsize
            or hashlib.sha256(image[start:start+size]).hexdigest() != asset['digest']
            or hashlib.sha256(image[palstart:palstart+palsize]).hexdigest() != asset['palette_digest']):
        raise formats.AssetError('The image resource changed. Scan ROM Explorer again.')
    pixels = unpack(image[start:start+size], 320*240)
    colors = palette(image[palstart:palstart+palsize])
    if pixels is None or colors is None:
        raise formats.AssetError('The image resource changed. Scan ROM Explorer again.')
    result = formats.preview(pixels+colors, dict(format='ci8', width=320, height=240, offset=0,
                                                  palette_offset=len(pixels)))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=start)
    return result
