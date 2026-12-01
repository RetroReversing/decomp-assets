"""Indexed resource images backed by a complete captured decoded image."""
import hashlib
import struct

from .. import formats

LAYOUT = 'indexed-bitstream-image'
_MAX_OUTPUT = 8 * 1024 * 1024


def unpack(data, size):
    """Decode a bounded MSB-first literal and sliding-window bitstream."""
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
                    return bytes(out) if len(out) == size else None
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
