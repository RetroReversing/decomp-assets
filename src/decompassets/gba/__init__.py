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
- pucrunch.py: Pucrunch streams, which end exactly where their header says.
- screen_maps.py: maps of tiles kept as they are, where nothing else is found.
- level_maps.py: scrolling layers kept each as one block of tiles and map, and the palettes drawn before them.
- sprite_files.py: animated sprites kept each as one block of animation tables and frames.
- picture_tables.py: 16-bit bitmaps a pointer table lists one picture apart.
- sample_tables.py: sound samples a game's own table lists with their lengths.
- ../doom_wad.py: the WAD files of a Doom-family engine, one a level.
- cheat_lists.py: the built-in cheat list of a cheat cartridge.
- startup.py: the starting values of the variables, which the start-up code copies to RAM.
- uses.py: maps, colours and tables that only the code that reads them tells about.
- pictures.py: bitmaps and tiles whose shape only their pixels tell, from those streams and from the code's copies.
- gax.py: the sample banks, instruments and song data of the GAX sound engine.
- sound_bank.py: a sound bank of self-relative sections: instruments, sound effects, songs and samples.

canvas.py draws the tiles for them. `regions` finds them all; `preview` draws a picture, a sprite, a layer or a palette,
lists objects, names or button presses, or plays a sample.
"""
from __future__ import annotations

from .. import crc_tables, doom_wad
from . import (
    bios,
    cheat_lists,
    dpak,
    gax,
    level_maps,
    levels,
    loads,
    lzw,
    picture_tables,
    pictures,
    pucrunch,
    sample_tables,
    screen_maps,
    sound_bank,
    sprite_files,
    sprite_frames,
    sprites,
    stage_tables,
    startup,
    tile_stages,
    uses,
)


def regions(image, *, check=lambda: None, **kwargs):
    """Every asset found in `image`, as dicts with `offset`, `size`, `kind`, `label`, `confidence` and `reason`."""
    streams = lzw.find(image, check=check)
    archives = dpak.regions(image, streams, check=check)
    listed = {r['offset'] for r in archives}
    # The files themselves come last: whatever is known about their bytes says more than which file they are in.
    files = [r for r in archives if r['kind'] == 'archive file']
    found = ([r for r in archives if r['kind'] != 'archive file']
             + [lzw.region(start, stream) for start, stream in streams.items() if start not in listed]
             + gax.regions(image, check=check) + sound_bank.regions(image, check=check)
             + cheat_lists.regions(image, check=check) + doom_wad.regions(image, check=check)
             + sample_tables.regions(image, check=check) + picture_tables.regions(image, check=check)
             + _drawn(image, check))
    memory = startup.Memory(image)
    found += cheat_lists.seed_tables(image, uses.pointed(image, memory))
    # What the code does with the bytes nothing else explains, then what they only look like.
    found += uses.regions(image, _spans(found+files+crc_tables.regions(image)+startup.regions(memory)), memory, check=check)
    maps = screen_maps.regions(image, _spans(found+files), check=check)
    return found+maps+startup.regions(memory)+files


def _spans(regions):
    return [(r['offset'], r['offset']+r['size']) for r in regions]


def _drawn(image, check):
    """Sprites, stages and pictures, those with a structure of their own before those only their pixels tell."""
    copies = loads.find(image, check=check)
    layers = level_maps.find(image, check=check)
    # (only a cartridge with such layers or sprites is searched for their palettes, which takes a second)
    palettes = level_maps.palettes(image) if layers or sprite_files.present(image) else []
    structured = (sprite_frames.regions(image, copies, check=check) + tile_stages.regions(image, check=check)
                  + level_maps.regions(image, layers, colours=palettes, check=check)
                  + sprite_files.regions(image, palettes=palettes, check=check))
    named = {r['offset'] for r in structured}
    return (structured + bios.regions(image, bios.find(image, check=check), copies, skip=named, check=check)
            + pucrunch.regions(image, pucrunch.find(image, check=check), copies)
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
    if layout in (level_maps.MAP, level_maps.PALETTE):
        return level_maps.preview(image, asset, selection)
    if layout == sprite_files.SPRITE:
        return sprite_files.preview(image, asset, selection)
    if layout == sprite_frames.LAYOUT:
        return sprite_frames.preview(image, asset, selection)
    if layout in (tile_stages.LAYER, tile_stages.PALETTE):
        return tile_stages.preview(image, asset, selection)
    if layout == bios.IMAGE:
        return bios.preview(image, asset, selection)
    if layout == pucrunch.IMAGE:
        return pucrunch.preview(image, asset, selection)
    if layout == cheat_lists.LAYOUT:
        return cheat_lists.preview(image, asset, selection)
    if layout in (pictures.TILES, pictures.PALETTE):
        return pictures.preview(image, asset, selection)
    if layout == gax.SAMPLE:
        return gax.preview(image, asset, selection)
    if layout == sample_tables.SAMPLE:
        return sample_tables.preview(image, asset, selection)
    if layout == picture_tables.BITMAP:
        return picture_tables.preview(image, asset, selection)
    if layout == sound_bank.SAMPLE:
        return sound_bank.preview(image, asset, selection)
    return None
