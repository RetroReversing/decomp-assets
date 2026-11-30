"""Textures whose pixels and palettes are linked by checked scene materials."""
import base64
import binascii
import hashlib
import struct

from .. import formats
from . import runtime_chunked_scene_models

LAYOUT = 'runtime-scene-material-textures'
_MAX_TEXTURES = 4096
_MAX_PNG = 2*1024*1024
_MAX_TOTAL = 128*1024*1024


def _png(material):
    url = material.get('image', '')
    if not isinstance(url, str) or not url.startswith('data:image/png;base64,') or len(url) > 3*_MAX_PNG:
        raise ValueError
    data = base64.b64decode(url.partition(',')[2], validate=True)
    if (not 24 <= len(data) <= _MAX_PNG or data[:8] != b'\x89PNG\r\n\x1a\n'
            or data[12:16] != b'IHDR'):
        raise ValueError
    width, height = struct.unpack_from('>II', data, 16)
    if not 1 <= width <= 1024 or not 1 <= height <= 1024:
        raise ValueError
    return data, width, height


def regions(image, models, *, check=lambda: None, progress=lambda _: None):
    """Expose complete checked material images without assuming archive dimensions."""
    result, total, count = [], 0, 0
    for number, source in enumerate(models):
        check()
        if source.get('layout') != runtime_chunked_scene_models.LAYOUT:
            continue
        if not number % 16:
            progress(dict(phase='Linking scene material textures', done=number, total=len(models)))
        # Captured poses and frame groups use the same static scene materials.
        meshes = [m for m in source.get('meshes', ()) if 'pose' not in m and 'frame_group' not in m]
        if not meshes:
            continue
        model = dict(source, meshes=meshes)
        textures, seen = [], set()
        for slot in range(len(meshes)):
            check()
            try:
                preview = runtime_chunked_scene_models.preview(image, model, {'mesh': slot})
                for material, item in enumerate(preview.get('materials', ())):
                    data, width, height = _png(item)
                    fmt = str(item.get('name', '')).split(' ', 1)[0].lower()
                    if fmt not in ('ci4', 'ci8'):
                        continue
                    digest = hashlib.sha256(data).hexdigest()
                    if digest in seen:
                        continue
                    total += len(data)
                    count += 1
                    if total > _MAX_TOTAL or count > _MAX_TEXTURES:
                        break
                    seen.add(digest)
                    textures.append(dict(name=f'Texture {len(textures)+1}', width=width, height=height,
                        frames=1, palettes=1, levels=[dict(width=width, height=height, offset=0)],
                        preview_settings=dict(format=fmt, width=width, height=height, material_digest=digest),
                        mesh=slot, material=material, digest=digest))
            except (formats.AssetError, ValueError, TypeError, binascii.Error, struct.error):
                continue
            if total > _MAX_TOTAL or count > _MAX_TEXTURES:
                break
        if textures:
            first = textures[0]
            result.append(dict(offset=source['offset'], size=source['size'], kind='image', media='image',
                layout=LAYOUT, label='Scene material textures', confidence='validated', model_source=model,
                textures=textures, texture_count=len(textures), format=first['preview_settings']['format'], width=first['width'],
                height=first['height'], frames=1, palettes=1,
                preview_settings=dict(source='rom', format='auto', offset=source['offset']),
                reason='A bounded scene material links these pixels and palette to a verified model resource.'))
        if total > _MAX_TOTAL or count > _MAX_TEXTURES:
            break
    return result


def preview(image, asset, selection):
    try:
        index = formats.integer(selection.get('texture', 0), 'Texture', 0, len(asset['textures'])-1)
        item = asset['textures'][index]
        for key in ('frame', 'palette', 'mip'):
            formats.integer(selection.get(key, 0), key.capitalize(), 0, 0)
        source = asset['model_source']
        if source['offset'] != asset['offset'] or source['size'] != asset['size']:
            raise ValueError
        model = runtime_chunked_scene_models.preview(image, source, {'mesh': item['mesh']})
        material_index = item['material']
        if type(material_index) is not int or not 0 <= material_index < len(model['materials']):
            raise ValueError
        material = model['materials'][material_index]
        data, width, height = _png(material)
        fmt = str(material.get('name', '')).split(' ', 1)[0].lower()
        if (fmt not in ('ci4', 'ci8') or fmt != item['preview_settings']['format']
                or hashlib.sha256(data).hexdigest() != item['digest']
                or item['preview_settings']['material_digest'] != item['digest']
                or (width, height) != (item['width'], item['height'])):
            raise ValueError
    except (formats.AssetError, IndexError, KeyError, TypeError, ValueError, binascii.Error, struct.error):
        raise formats.AssetError('The linked scene texture changed. Scan ROM Explorer again.') from None
    return dict(media='image', mime='image/png', data_url=material['image'],
        details=dict(width=width, height=height, format=item['preview_settings']['format'],
                     note='Pixel format and dimensions come from the linked model material.'),
        settings=dict(asset['preview_settings'], texture=index))
