"""Indexed texture banks with palette-bearing 1173 compressed images.

A table of flagged 24-bit offsets follows the aligned texture data. The game's
loader describes the record header and palettes in its public decompilation:
https://github.com/n64decomp/perfect_dark/blob/master/src/game/texdecompress.c
"""
import zlib

from .. import formats

LAYOUT = 'rare-indexed-textures'
MAX_RECORD = 0x10000
MAX_ENTRIES = 8192


def _record(image, start, end):
    if not 0 <= start < end <= len(image) or end - start > MAX_RECORD:
        return None
    raw = image[start:end]
    if len(raw) < 10 or not raw[0] & 0x40 or raw[1] not in (9, 10, 11, 12):
        return None
    count = raw[2] + 1
    if raw[1] in (10, 12) and count > 16:
        return None
    pos = 3 + count * 2
    if pos + 7 > len(raw):
        return None
    width, height = raw[pos:pos+2]
    expected = ((width + 1) // 2 if raw[1] in (10, 12) else width) * height
    if not width or not height or width * height > 4096 or raw[pos+2:pos+4] != b'\x11\x73':
        return None
    if int.from_bytes(raw[pos+4:pos+7], 'big') != expected:
        return None
    try:
        inflater = zlib.decompressobj(-15)
        pixels = inflater.decompress(raw[pos+7:], expected + 1)
    except zlib.error:
        return None
    if not inflater.eof or len(pixels) != expected:
        return None
    if raw[1] in (10, 12):
        used = [((pixels[y*((width+1)//2)+x//2] >> (4 if x % 2 == 0 else 0)) & 15)
                for y in range(height) for x in range(width)]
    else:
        used = pixels
    if max(used, default=0) >= count:
        return None
    return dict(offset=start, end=end, width=width, height=height, count=count,
                format=raw[1], indices=pixels, palette=bytes(raw[3:pos]))


def _table(image, table, check=lambda: None):
    if table < 0 or table + 16 > len(image) or image[table+1:table+8] != bytes(7):
        return None
    offsets = []
    for i in range(min(MAX_ENTRIES, (len(image)-table)//8)):
        if i % 256 == 0:
            check()
        row = image[table+8*i:table+8*i+8]
        if row[4:] != bytes(4):
            break
        offset = int.from_bytes(row[1:4], 'big')
        if offsets and (offset < offsets[-1] or offset - offsets[-1] > MAX_RECORD):
            break
        offsets.append(offset)
    if len(offsets) < 16 or not offsets[-1]:
        return None
    base = table - ((offsets[-1]+15) & ~15)
    if base < 0 or base % 16 or offsets[-1] > table-base:
        return None
    records = []
    for i, (start, end) in enumerate(zip(offsets, offsets[1:])):
        if i % 256 == 0:
            check()
        if start == end:
            continue
        found = _record(image, base+start, base+end)
        if found:
            records.append((i, found))
    if len(records) < 8:
        return None
    return base, offsets[-1], records


def regions(image, *, check=lambda: None, **kwargs):
    result = []
    for table in range(0, len(image)-16, 8):
        if table % 0x10000 == 0:
            check()
        if (image[table+1:table+8] != bytes(7) or image[table+12:table+16] != bytes(4)
                or not 0 < int.from_bytes(image[table+9:table+12], 'big') <= 4096):
            continue
        found = _table(image, table, check)
        if not found:
            continue
        base, size, records = found
        items = [dict(label=f'Texture {i}', size=r['end']-r['offset'], frames=1, palettes=1,
                      preview_settings=dict(width=r['width'], height=r['height'], format='ci4' if r['format'] in (10, 12) else 'ci8'),
                      levels=[dict(width=r['width'], height=r['height'], offset=0)]) for i, r in records]
        result.append(dict(offset=base, size=size, kind='image', media='image', layout=LAYOUT,
            confidence='validated', label=f'Compressed texture bank · {len(items)} images', table=table,
            textures=items, texture_count=len(items), record_indices=[i for i, _ in records], frames=1, palettes=1, levels=items[0]['levels'],
            preview_settings=dict(format='auto', source='rom', offset=base, texture=0),
            reason='A bounded offset table connects complete compressed index streams to their own palettes.'))
    return result


def preview(image, asset, selection):
    indices = asset.get('record_indices', [])
    index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(indices)-1)
    table, base, size = asset['table'], asset['offset'], asset['size']
    pos = table + 8 * indices[index]
    if (not 0 <= base < table <= len(image) or pos < table or pos + 16 > len(image)
            or image[pos+4:pos+8] != bytes(4) or image[pos+12:pos+16] != bytes(4)):
        raise formats.AssetError('The texture bank changed. Scan ROM Explorer again.')
    start = int.from_bytes(image[pos+1:pos+4], 'big')
    end = int.from_bytes(image[pos+9:pos+12], 'big')
    record = _record(image, base+start, base+end) if 0 <= start < end <= size else None
    if not record:
        raise formats.AssetError('The texture record changed. Scan ROM Explorer again.')
    four = record['format'] in (10, 12)
    palette = record['palette'] + bytes(((16 if four else 256)-record['count'])*2)
    raw = record['indices'] + palette
    options = dict(format='ci4' if four else 'ci8', width=record['width'], height=record['height'], offset=0,
                   palette_offset=len(record['indices']),
                   palette_format='rgba5551-be' if record['format'] in (9, 10) else 'ia16')
    result = formats.preview(raw, options)
    result['settings'] = dict(format='auto', source='rom', offset=asset['offset'], texture=index)
    result['details'].update(texture=index, palette_colours=record['count'], note=asset['reason'])
    return result
