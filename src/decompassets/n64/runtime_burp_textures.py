"""Task-drawn textures in bounded, independently indexed deflate members."""

from . import runtime_burp_models, runtime_erz_task_textures

_MAX_PROBES = 8192
_MAX_EXPANDED = 256 * 1024 * 1024
_MAX_ITEMS = 512


def regions(image, snapshots, *, check=lambda: None):
    captures = runtime_erz_task_textures.observations(snapshots, check)
    if not captures:
        return []
    result = []
    probes = expanded = 0
    for base, entries in runtime_burp_models.archives(image, check):
        for offset, packed, size, flags in entries:
            check()
            if flags != 0x04000000:
                continue
            probes += 1
            expanded += size
            if probes > _MAX_PROBES or expanded > _MAX_EXPANDED:
                return result
            raw = runtime_burp_models.unpack(image, base+offset, packed, size)
            if raw is None:
                continue
            textures = {}
            for pixels, palette, kind, width, height, swapped, palette_format in captures:
                at = raw.find(pixels)
                if at < 0 or raw.find(pixels, at+1) >= 0:
                    continue
                settings = dict(format=kind, width=width, height=height, offset=at)
                offsets, counts = [], []
                if palette:
                    pal = raw.find(palette)
                    if pal < 0 or raw.find(palette, pal+1) >= 0 or len(set(palette)) < 4:
                        continue
                    settings.update(palette_offset=pal, palette_format=palette_format)
                    offsets.append(pal)
                    counts.append(len(palette)//2)
                key = tuple(settings.values())
                textures[key] = dict(preview_settings=settings, frames=1, palettes=len(offsets),
                                     palette_offsets=offsets, palette_entries=counts,
                                     levels=[dict(width=width, height=height, offset=0)],
                                     swapped=swapped, texel_bytes=len(pixels))
                if len(textures) >= _MAX_ITEMS:
                    break
            if textures:
                rows = list(textures.values())
                start = base + offset
                result.append(dict(offset=start, size=packed, expanded_size=size, kind='image',
                    layout='runtime-deflate-textures', codec='deflate', label='Task-drawn packed textures',
                    confidence='validated', textures=rows, frames=1, palettes=rows[0]['palettes'],
                    levels=rows[0]['levels'], preview_settings=dict(source='rom', format='auto', offset=start),
                    reason='A complete graphics task draws these texels and palette; both match a bounded decoded resource.'))
    return result
