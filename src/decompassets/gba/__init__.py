"""Game Boy Advance recognisers, found by their own structure: no per-game offsets.

- lzw.py: streams with an `LZW.` header (9 to 12 bit codes, clear 0x100, end 0x101), accepted only when they
  decode to exactly the size the header states.
- dpak.py: `DPAK` archives, and the pictures (palette, 4bpp tiles, screen map) some of their files hold.
- sprites.py: the sprite pack of such an archive, with every animation frame.
- levels.py: its level pack: scrolling layers, palettes, placed objects and the entities' names.
- stage_tables.py: its stages' height maps and recorded demos.
- gax.py: the sample banks, instruments and song data of the GAX sound engine.

canvas.py draws the tiles for them. `regions` finds them all; `preview` draws a picture, a sprite, a level's layer or a
palette, lists objects, names or button presses, or plays a sample.
"""
from __future__ import annotations

from . import dpak, gax, levels, lzw, sprites, stage_tables


def regions(image, *, check=lambda: None, **kwargs):
    """Every asset found in `image`, as dicts with `offset`, `size`, `kind`, `label`, `confidence` and `reason`."""
    streams = lzw.find(image, check=check)
    archives = dpak.regions(image, streams, check=check)
    listed = {r['offset'] for r in archives}
    # The files themselves come last: whatever is known about their bytes says more than which file they are in.
    files = [r for r in archives if r['kind'] == 'archive file']
    return ([r for r in archives if r['kind'] != 'archive file']
            + [lzw.region(start, stream) for start, stream in streams.items() if start not in listed]
            + gax.regions(image, check=check) + files)


def preview(image, asset, selection):
    """A browser preview of a GBA asset from `regions`, or None for one with nothing of its own to show."""
    layout = asset.get('layout')
    if layout in (dpak.TILES, dpak.PALETTE):
        return dpak.preview(image, asset)
    if layout in (sprites.SPRITE, sprites.TILES, sprites.PALETTES):
        return sprites.preview(image, asset, selection)
    if layout in (levels.LAYER, levels.PALETTE, levels.OBJECTS, levels.NAMES):
        return levels.preview(image, asset, selection)
    if layout in (stage_tables.HEIGHTS, stage_tables.DEMO):
        return stage_tables.preview(image, asset, selection)
    if layout == gax.SAMPLE:
        return gax.preview(image, asset, selection)
    return None
