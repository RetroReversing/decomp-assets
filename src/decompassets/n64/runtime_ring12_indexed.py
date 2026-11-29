"""Indexed textures in bounded ring-LZ records proven by captured graphics loads."""
import hashlib

from .. import formats
from .paired_resource_textures import _COMMAND, _LOAD, _PALETTE

LAYOUT = 'runtime-ring12-indexed'
_MAX_PIXELS = 65536
_MAX_MATCHES = 64


def _decode(source, count, check):
    """Decode a bounded 4 KiB ring stream and require only zero alignment."""
    ring = bytearray(b' '*0xfee+bytes(18))
    written = bytearray(b'\x01'*0xfee+bytes(18))
    cursor, dest, out = 0, 0xfee, bytearray()
    try:
        while len(out) < count:
            check()
            flags = source[cursor]
            cursor += 1
            for bit in range(8):
                if flags & (1 << bit):
                    values = (source[cursor],)
                    cursor += 1
                else:
                    low, high = source[cursor:cursor+2]
                    cursor += 2
                    start = low | ((high & 0xf0) << 4)
                    values = range(min((high & 15)+3, count-len(out)))
                for index in values:
                    if not flags & (1 << bit):
                        read = (start+index) & 4095
                        if not written[read]:
                            return None
                        value = ring[read]
                    else:
                        value = index
                    out.append(value)
                    ring[dest] = value
                    written[dest] = 1
                    dest = (dest+1) & 4095
                if len(out) == count:
                    return bytes(out) if len(source)-cursor <= 8 and not any(source[cursor:]) else None
    except (IndexError, ValueError):
        return None
    return None



def containing_record(image, offset, *, check=lambda: None):
    """Find a unique fully decoded size-prefixed record containing a byte offset.

    Return the encoded payload span and its decoded bytes. Limits keep malformed
    files from forcing unbounded work when a caller examines a possible pointer.
    """
    if not 0 <= offset < len(image):
        return None
    found = []
    attempts = total = 0
    start = max(0, offset-0x80000) & ~7
    for at in range(start, offset+1, 8):
        if at % 0x4000 == 0:
            check()
        if at+8 > len(image) or image[at+4:at+8] != bytes(4):
            continue
        output = int.from_bytes(image[at:at+2], 'big')*8
        size = int.from_bytes(image[at+2:at+4], 'big')*8
        if (not 16 <= output <= 524280 or not 0 < size <= output*2+16
                or not at+8 <= offset < at+8+size <= len(image)):
            continue
        attempts += 1
        total += output*2
        if attempts > 512 or total > 16*1024*1024:
            return None
        decoded = next((raw for n in (output, output-8)
                        if (raw := _decode(image[at+8:at+8+size], n, check)) is not None), None)
        if decoded is not None:
            found.append((at+8, at+8+size, decoded))
            if len(found) > 1:
                return None
    return found[0] if found else None

def regions(image, snapshots, *, check=lambda: None):
    """Match complete captured pixels and their TLUT to cartridge records."""
    found = {}
    for ram in snapshots:
        seen = set()
        for match in _LOAD.finditer(ram):
            check()
            at = match.start()
            if at % 8 or at < 48:
                continue
            source, load, sync, block, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
            kind, depth = tile[0] >> 21 & 7, tile[0] >> 19 & 3
            if (kind != 2 or depth not in (0, 1)
                    or sync != (0xe6000000, 0) or pipe != (0xe7000000, 0)
                    or bounds[0] != 0xf2000000 or bounds[1] & 0x003003
                    or tile[1] >> 24 != bounds[1] >> 24 or load[1] >> 24 != block[1] >> 24
                    or (source[0] & 0x00f80000) != (load[0] & 0x00f80000)):
                continue
            width, height = ((bounds[1] >> 14) & 1023)+1, ((bounds[1] >> 2) & 1023)+1
            stride = (width*(4 << depth)+7)//8
            count = stride*height
            if (width % (2 if depth == 0 else 1) or not 128 <= count <= _MAX_PIXELS
                    or (tile[0] >> 9 & 511)*8 != stride
                    or (((block[1] >> 12 & 0xfff)+1)*(4 << (load[0] >> 19 & 3))) < count*8):
                continue
            if not (source[1] < len(ram) or 0x80000000 <= source[1] < 0xc0000000):
                continue
            ptr = source[1] & 0x1fffffff
            if ptr+count > len(ram) or not _PALETTE.match(ram, at-48):
                continue
            palcmd, palptr = _COMMAND.unpack_from(ram, at-48)
            _, palette_tile = _COMMAND.unpack_from(ram, at-32)
            _, tlut = _COMMAND.unpack_from(ram, at-16)
            if not (palptr < len(ram) or 0x80000000 <= palptr < 0xc0000000):
                continue
            palptr &= 0x1fffffff
            entries = 16 if depth == 0 else 256
            first = ((tile[1] >> 20) & 15)*16 if depth == 0 else 0
            palptr += first*2
            pal_size = entries*2
            if (palcmd != 0xfd100000 or palette_tile >> 24 != tlut >> 24
                    or ((tlut >> 14) & 1023)+1 < first+entries
                    or _COMMAND.unpack_from(ram, at-8) != (0xe7000000, 0) or palptr+pal_size > len(ram)):
                continue
            observed = (ptr, count, palptr, width, height, depth)
            if observed in seen:
                continue
            seen.add(observed)
            pixels, palette = bytes(ram[ptr:ptr+count]), bytes(ram[palptr:palptr+pal_size])
            if len(set(pixels)) < 4 or len(set(palette)) < 4:
                continue
            palette_offset = image.find(palette)
            if palette_offset < 0 or image.find(palette, palette_offset+1) >= 0:
                continue
            # A full first literal group provides a selective cartridge anchor;
            # every accepted stream is decoded and compared in its entirety.
            marker = b'\xff'+pixels[:8]
            offset = image.find(marker)
            attempts = 0
            matches = []
            while offset >= 8 and attempts < _MAX_MATCHES:
                attempts += 1
                out_size = int.from_bytes(image[offset-8:offset-6], 'big')*8
                size = int.from_bytes(image[offset-6:offset-4], 'big')*8
                if (image[offset-4:offset] == bytes(4) and count <= out_size <= count+8
                        and 0 < size <= count*2+16 and offset+size <= len(image)):
                    raw = _decode(image[offset:offset+size], count, check)
                    if raw == pixels:
                        matches.append((offset-8, size+8))
                offset = image.find(marker, offset+1)
            if len(matches) != 1 or offset >= 0:
                continue
            start, size = matches[0]
            fmt = 'ci4' if depth == 0 else 'ci8'
            key = start, width, height, palette_offset, fmt
            found[key] = dict(offset=start, size=size, kind='image', media='image',
                layout=LAYOUT, confidence='validated', width=width, height=height,
                palette_offset=palette_offset, format=fmt, digest=hashlib.sha256(pixels+palette).hexdigest(),
                label=f'{width}×{height} {fmt.upper()} · captured palette',
                preview_settings=dict(source='rom', format='auto', offset=start),
                reason='The runtime load and palette match a complete decoded cartridge record; '
                       'the palette preview defaults to RGBA5551 because its mode was not captured.')
    return list(found.values())


def preview(image, asset, selection):
    offset, size = asset['offset'], asset['size']
    width, height, pal, fmt = asset['width'], asset['height'], asset['palette_offset'], asset['format']
    if fmt not in ('ci4', 'ci8') or width <= 0 or height <= 0 or fmt == 'ci4' and width % 2:
        raise formats.AssetError('The indexed texture format changed. Scan ROM Explorer again.')
    pal_size = 32 if fmt == 'ci4' else 512
    if offset < 0 or size < 8 or offset+size > len(image) or pal < 0 or pal+pal_size > len(image):
        raise formats.AssetError('The compressed texture bounds changed. Scan ROM Explorer again.')
    count = width*height//2 if fmt == 'ci4' else width*height
    if (not 128 <= count <= _MAX_PIXELS or image[offset+4:offset+8] != bytes(4)
            or not count <= int.from_bytes(image[offset:offset+2], 'big')*8 <= count+8
            or int.from_bytes(image[offset+2:offset+4], 'big')*8 != size-8):
        raise formats.AssetError('The compressed texture header changed. Scan ROM Explorer again.')
    raw = _decode(image[offset+8:offset+size], count, lambda: None)
    palette = image[pal:pal+pal_size]
    if raw is None or hashlib.sha256(bytes(raw)+palette).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed texture or palette changed. Scan ROM Explorer again.')
    palette_format = selection.get('palette_format', 'rgba5551-be')
    if palette_format not in ('rgba5551-be', 'ia16'):
        raise formats.AssetError('Choose RGBA5551 or IA16 for the captured palette.')
    result = formats.preview(bytes(raw)+palette, dict(format=fmt, width=width, height=height,
                                                       offset=0, palette_offset=len(raw),
                                                       palette_format=palette_format))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=offset, palette_format=palette_format)
    return result
