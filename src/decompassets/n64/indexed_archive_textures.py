"""Textures and palettes loaded by closed meshes in indexed archive members."""

import hashlib

from .. import formats
from . import display_lists, indexed_archive_models, indexed_runtime_archive

LAYOUT = 'indexed-archive-textures'
_MAX_EXPANDED = 128 * 1024 * 1024
_MAX_TEXTURES = 1024


def textures(data, check=lambda: None):
    """Resolve only bounded segment-three loads in a closed, validated mesh."""
    found = {}
    for mesh in indexed_archive_models.meshes(data, check):
        end = mesh['offset'] + mesh['size']
        # _textures normally looks beyond a group for the next draw. Here a
        # later list may inherit different state, so do not cross this list.
        bounded = memoryview(data)[:end]
        for item in display_lists._textures(bounded, dict(start=mesh['offset'], end=end-8)):
            check()
            fmt = item['fmt']
            if fmt not in ('ci4', 'ci8') or item['space'] != 3 or item.get('swapped'):
                continue
            offset, size = item['address'], item['bytes']
            palette, entries = item.get('palette_address'), item.get('palette_entries')
            # Data before the list cannot be a command accidentally read as a texture.
            if (item.get('palette_space') != 3 or entries != (16 if fmt == 'ci4' else 256)
                    or palette is None or not 0 <= offset <= mesh['offset']-size
                    or not 0 <= palette <= mesh['offset']-entries*2):
                continue
            key = (offset, fmt, item['width'], item['height'], palette, item['palette_format'])
            found.setdefault(key, dict(offset=offset, width=item['width'], height=item['height'],
                                       format=fmt, palette_offset=palette, palette_format=item['palette_format']))
            if len(found) >= _MAX_TEXTURES:
                return list(found.values())
    return list(found.values())


def regions(image, *, check=lambda: None, **kwargs):
    rows = indexed_runtime_archive.members(image, check) or indexed_runtime_archive.compressed_members(image, check)
    result = []
    expanded = 0
    for row in rows:
        check()
        if 'vram' in row and row['vram'] >> 24 not in (3, 4, 5, 11):
            continue
        try:
            data = indexed_runtime_archive.unpack(image, row)
        except formats.AssetError:
            continue
        expanded += len(data)
        if expanded > _MAX_EXPANDED:
            break
        found = textures(data, check)
        if not found:
            continue
        choices = [dict(label=f'Texture {i+1}', **item, frames=1, palettes=1,
                        levels=[dict(width=item['width'], height=item['height'], offset=0)],
                        preview_settings=dict(format=item['format'], offset=item['offset'],
                                              width=item['width'], height=item['height']))
                   for i, item in enumerate(found)]
        result.append(dict(offset=row['start'], size=row['end']-row['start'], compressed=row['compressed'],
                           digest=hashlib.sha256(data).hexdigest(), kind='image', media='image', layout=LAYOUT,
                           confidence='inferred', label=f'Archive member {row["index"]} textures', textures=choices,
                           texture_count=len(choices), width=choices[0]['width'], height=choices[0]['height'],
                           frames=1, palettes=1,
                           preview_settings=dict(format='auto', source='rom', offset=row['start'], texture=0),
                           reason='A closed mesh loads these bounded textures and palettes from the same archive member; runtime use is not established.'))
    return result


def preview(image, asset, selection):
    row = dict(start=asset['offset'], end=asset['offset']+asset['size'], compressed=asset['compressed'])
    data = indexed_runtime_archive.unpack(image, row)
    if hashlib.sha256(data).hexdigest() != asset['digest']:
        raise formats.AssetError('The archive texture resource changed. Scan ROM Explorer again.')
    slot = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
    item = asset['textures'][slot]
    opts = {key: item[key] for key in ('format', 'offset', 'width', 'height', 'palette_offset', 'palette_format')}
    result = formats.preview(data, opts)
    result['settings'] = dict(asset['preview_settings'], texture=slot)
    result['details']['note'] = asset['reason']
    return result
