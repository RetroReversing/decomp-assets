"""Game Boy Advance recognisers, found by their own structure: no per-game offsets.

- lzw.py: streams with an `LZW.` header (9 to 12 bit codes, clear 0x100, end 0x101), accepted only when they
  decode to exactly the size the header states.
- dpak.py: `DPAK` archives, and the pictures (palette, 4bpp tiles, screen map) some of their files hold.
- sprites.py: the sprite pack of such an archive, with every animation frame.
- levels.py: its level pack: scrolling layers, palettes, placed objects and the entities' names.
- stage_tables.py: its stages' height maps and recorded demos.
- loads.py: what the code copies into palette and video memory, for the colours and the tiles nothing else describes.
- sprite_frames.py: sprites kept as a table of pointers to their frames' tiles and to how the pieces go together.
- tile_stages.py: stages of two scrolling layers drawn from blocks of 2 by 2 tiles.
- bios.py: the LZ77 and run-length streams the console's BIOS unpacks.
- pictures.py: bitmaps and tiles whose shape only their pixels tell, from those streams and from the code's copies.
- gax.py: the sample banks, instruments and song data of the GAX sound engine.

canvas.py draws the tiles for them. `regions` finds them all; `preview` draws a picture, a sprite, a layer or a palette,
lists objects, names or button presses, or plays a sample.
"""
from __future__ import annotations

from . import bios, dpak, gax, levels, loads, lzw, pictures, sprite_frames, sprites, stage_tables, tile_stages


def regions(image, *, check=lambda: None, **kwargs):
    """Every asset found in `image`, as dicts with `offset`, `size`, `kind`, `label`, `confidence` and `reason`."""
    streams = lzw.find(image, check=check)
    archives = dpak.regions(image, streams, check=check)
    listed = {r['offset'] for r in archives}
    # The files themselves come last: whatever is known about their bytes says more than which file they are in.
    files = [r for r in archives if r['kind'] == 'archive file']
    return ([r for r in archives if r['kind'] != 'archive file']
            + [lzw.region(start, stream) for start, stream in streams.items() if start not in listed]
            + gax.regions(image, check=check) + _drawn(image, check) + files)


def _drawn(image, check):
    """Sprites, stages and pictures, those with a structure of their own before those only their pixels tell."""
    copies = loads.find(image, check=check)
    structured = sprite_frames.regions(image, copies, check=check) + tile_stages.regions(image, check=check)
    named = {r['offset'] for r in structured}
    return (structured + bios.regions(image, bios.find(image, check=check), copies, skip=named, check=check)
            + [r for r in pictures.regions(image, copies, check=check) if r['offset'] not in named])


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
    if layout == sprite_frames.LAYOUT:
        return sprite_frames.preview(image, asset, selection)
    if layout in (tile_stages.LAYER, tile_stages.PALETTE):
        return tile_stages.preview(image, asset, selection)
    if layout == bios.IMAGE:
        return bios.preview(image, asset, selection)
    if layout in (pictures.TILES, pictures.PALETTE):
        return pictures.preview(image, asset, selection)
    if layout == gax.SAMPLE:
        return gax.preview(image, asset, selection)
    return None
