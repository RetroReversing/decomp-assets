"""Match task-drawn textures to checksum-verified compressed resources."""

from . import runtime_task_textures

_MAX_CAPTURES = 512
_MAX_BYTES = 32 * 1024 * 1024


def observations(snapshots, check=lambda: None):
    """Keep complete drawn texels, and the complete palette for indexed tiles."""
    result = {}
    total = 0
    for pixels, palette, item in runtime_task_textures.observations(snapshots, check=check, draws_only=True):
        width, height, kind = item['width'], item['height'], item['fmt']
        if not (8 <= width <= 1024 and 2 <= height <= 512 and 64 <= len(pixels) <= 65536
                and len(pixels) % height == 0 and len(set(pixels)) >= 4):
            continue
        if item.get('swapped') and len(pixels) // height % 8:
            continue
        if kind in ('ci4', 'ci8'):
            entries = 16 if kind == 'ci4' else 256
            if (not palette or len(palette) != entries * 2 or item.get('palette_space') != item['space']
                    or item.get('palette_format') not in ('rgba5551-be', 'ia16')):
                continue
        else:
            palette = b''
        key = (pixels, palette, kind, width, height, bool(item.get('swapped')), item.get('palette_format'))
        if key not in result:
            total += len(pixels) + len(palette)
            if len(result) >= _MAX_CAPTURES or total > _MAX_BYTES:
                return []
            result[key] = None
    return list(result)


def items(data, captures):
    """Find complete captured textures and adjacent palettes in one decoded block."""
    found = {}
    for pixels, palette, kind, width, height, swapped, palette_format in captures:
        offset = data.find(pixels + palette)
        if offset < 0 or data.find(pixels + palette, offset + 1) >= 0:
            continue
        options = dict(format=kind, width=width, height=height, offset=offset)
        palette_offsets, palette_entries = [], []
        if palette:
            options.update(palette_offset=offset + len(pixels), palette_format=palette_format)
            palette_offsets.append(offset + len(pixels))
            palette_entries.append(len(palette) // 2)
        key = (offset, kind, width, height, swapped, palette_format)
        found[key] = dict(preview_settings=options, frames=1, palettes=len(palette_offsets),
                          palette_offsets=palette_offsets, palette_entries=palette_entries,
                          levels=[dict(width=width, height=height, offset=0)],
                          swapped=swapped, texel_bytes=len(pixels))
    return list(found.values())
