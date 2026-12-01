"""Captured indexed sprites backed by bounded dictionary/run-length resources."""
import hashlib
import re
import struct
from collections import defaultdict

from .. import formats
from . import runtime_deflate_ci8

LAYOUT = 'runtime-dictionary-sprite'
_MAX_OUTPUT = 65536
_MAX_SOURCE = 65536
_MAX_SOURCES = 2048
_MAX_TRIALS = 8192
_MAX_DECODED = 64 * 1024 * 1024


def decode(source, dictionary):
    """Decode one complete resource, returning its pixels and consumed bytes."""
    if len(source) < 6 or len(dictionary) != 256 or source[0] not in (0x16, 0x17, 0x18):
        return None
    size = int.from_bytes(source[1:4], 'big')
    if not 0 < size <= _MAX_OUTPUT:
        return None
    kind = source[0]
    table = source[4:8] if kind == 0x18 else None
    if table is not None and len(table) != 4:
        return None
    default = source[4] if kind == 0x17 else 0
    pos = 8 if kind == 0x18 else 5 if kind == 0x17 else 4
    try:
        flags_size = source[pos]
        pos += 1
        if flags_size & 0x80:
            flags_size = ((flags_size & 0x7f) << 8) | source[pos]
            pos += 1
        flags_pos, commands = pos, pos + flags_size
        if commands >= len(source):
            return None
        bits = flags = 0
        out = bytearray()
        while len(out) < size:
            op = source[commands]
            commands += 1
            if op & 0x80:
                if not bits:
                    if flags_pos >= pos + flags_size:
                        return None
                    flags = source[flags_pos]
                    flags_pos += 1
                    bits = 8
                start = (op & 0x7f) * 2
                pair = dictionary[start:start+2]
                out.extend(pair[::-1] if flags & 0x80 else pair)
                flags = (flags << 1) & 0xff
                bits -= 1
            else:
                mode, value = op >> 5, op & 31
                if mode < 2:
                    length = mode + 1
                elif mode == 2:
                    length = (value & 7) + 3 if table is not None else value + 3
                    value = table[(value >> 3) & 3] if table is not None else default
                else:
                    length = source[commands]
                    commands += 1
                    if not length:
                        return None
                if len(out) + length > size:
                    return None
                out.extend(bytes((value,)) * length)
            if len(out) > size:
                return None
    except IndexError:
        return None
    return bytes(out), commands


def _dictionary_offsets(image, check, shift):
    """Find repeated, contiguous cartridge ranges naming complete 256-byte tables."""
    run = []
    for at in range(shift, len(image)-8, 8):
        if not at & 0xffff:
            check()
        start, end = struct.unpack_from('>II', image, at)
        if end - start == 256 and start <= len(image)-256:
            run.append(start)
        else:
            if len(run) >= 4:
                yield from run
            run = []
    if len(run) >= 4:
        yield from run


def _dictionaries(image, ram, check):
    seen = {}
    for shift in (0, 4):
        for offset in _dictionary_offsets(image, check, shift):
            raw = bytes(image[offset:offset+256])
            if raw not in seen and len(set(raw)) >= 4 and ram.find(raw) >= 0:
                seen[raw] = offset
                if len(seen) >= 64:
                    return seen
    return seen


def has_resources(image, check=lambda: None):
    return any(next(_dictionary_offsets(image, check, shift), None) is not None for shift in (0, 4))


def _unambiguous(results):
    by_view = defaultdict(list)
    for row in results.values():
        key = row['_pixel_digest'], row['width'], row['height'], row['palette']
        by_view[key].append(row)
    unique = [rows[0] for rows in by_view.values() if len(rows) == 1]
    for row in unique:
        del row['_pixel_digest']
    return unique


def regions(image, frames, *, check=lambda: None):
    """Require captured task pixels, complete loaded resource bytes and a loaded table."""
    results = {}
    trials = decoded = 0
    for ram, task in reversed(list(frames)):
        observed = list(runtime_deflate_ci8._observed(ram, task))
        targets = [(bytes(ram[address:address+width*height]), palette, width, height)
                   for address, width, height, palette in observed
                   if width * height >= 128 and len(set(ram[address:address+width*height])) >= 4]
        if not targets:
            continue
        tables = _dictionaries(image, ram, check)
        if not tables:
            continue
        candidates = 0
        for index, match in enumerate(re.finditer(b'[\x16-\x18]', image)):
            if not index % 4096:
                check()
            offset = match.start()
            if offset & 3 or offset + 64 > len(image):
                continue
            size = int.from_bytes(image[offset+1:offset+4], 'big')
            if not 128 <= size <= _MAX_OUTPUT or not any(len(pixels) <= size for pixels, _, _, _ in targets):
                continue
            prefix = bytes(image[offset:offset+64])
            if ram.find(prefix) < 0 or image.find(prefix) != offset or image.find(prefix, offset+1) >= 0:
                continue
            candidates += 1
            if candidates > _MAX_SOURCES:
                break
            source = bytes(image[offset:offset+_MAX_SOURCE])
            for table, table_offset in tables.items():
                trials += 1
                if trials > _MAX_TRIALS:
                    return _unambiguous(results)
                result = decode(source, table)
                if not result:
                    continue
                raw, used = result
                if ram.find(source[:used]) < 0:
                    continue
                decoded += len(raw)
                if decoded > _MAX_DECODED:
                    return _unambiguous(results)
                for pixels, palette, width, height in targets:
                    inner = raw.find(pixels)
                    if inner < 0 or raw.find(pixels, inner+1) >= 0:
                        continue
                    key = offset, table_offset, inner, width, height, palette
                    results[key] = dict(offset=offset, size=used, kind='image', media='image', layout=LAYOUT,
                        confidence='validated', label=f'{width}×{height} · captured indexed sprite',
                        width=width, height=height, inner_offset=inner, dictionary_offset=table_offset,
                        palette=palette.hex(), digest=hashlib.sha256(raw).hexdigest(),
                        _pixel_digest=hashlib.sha256(pixels).hexdigest(),
                        preview_settings=dict(source='rom', format='auto', offset=offset),
                        reason='A submitted task supplies the complete pixels and palette; the decoded resource, its complete source and dictionary are present in captured RAM and the cartridge.')
    # Different valid resources can produce identical observed pixels.
    return _unambiguous(results)


def preview(image, asset, selection):
    offset, size, table_offset = asset['offset'], asset['size'], asset['dictionary_offset']
    if offset < 0 or size <= 0 or offset + size > len(image) or table_offset < 0 or table_offset + 256 > len(image):
        raise formats.AssetError('The compressed sprite resource is outside the image. Scan ROM Explorer again.')
    result = decode(image[offset:offset+size], image[table_offset:table_offset+256])
    if not result or result[1] != size or hashlib.sha256(result[0]).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed sprite resource changed. Scan ROM Explorer again.')
    raw = result[0]
    width, height, inner = asset['width'], asset['height'], asset['inner_offset']
    try:
        palette = bytes.fromhex(asset['palette'])
    except (TypeError, ValueError):
        raise formats.AssetError('The captured sprite palette is invalid. Scan ROM Explorer again.') from None
    if len(palette) != 512 or inner < 0 or inner + width * height > len(raw):
        raise formats.AssetError('The captured sprite bounds changed. Scan ROM Explorer again.')
    pixels = raw[inner:inner+width*height]
    result = formats.preview(pixels+palette, dict(format='ci8', width=width, height=height,
                                                   offset=0, palette_offset=len(pixels)))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom', format='auto', offset=offset)
    return result
