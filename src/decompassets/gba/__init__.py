"""Game Boy Advance recognisers, found by their own structure: no per-game offsets.

- lzw.py: streams with an `LZW.` header (9 to 12 bit codes, clear 0x100, end 0x101), accepted only when they
  decode to exactly the size the header states.
- dpak.py: `DPAK` archives, and the pictures (palette, 4bpp tiles, screen map) some of their files hold.
- gax.py: the sample banks and song data of the GAX sound engine.

`regions` finds them all; `preview` draws a picture or a palette, or plays a sample.
"""
from __future__ import annotations

from . import dpak, gax, lzw


def regions(image, *, check=lambda: None, **kwargs):
    """Every asset found in `image`, as dicts with `offset`, `size`, `kind`, `label`, `confidence` and `reason`."""
    streams = lzw.find(image, check=check)
    archives = dpak.regions(image, streams, check=check)
    listed = {r['offset'] for r in archives}
    return (archives
            + [lzw.region(start, stream) for start, stream in streams.items() if start not in listed]
            + gax.regions(image, check=check))


def preview(image, asset, selection):
    """A browser preview of a GBA asset from `regions`, or None for one with nothing of its own to show."""
    layout = asset.get('layout')
    if layout in (dpak.TILES, dpak.PALETTE):
        return dpak.preview(image, asset)
    if layout == gax.SAMPLE:
        return gax.preview(image, asset, selection)
    return None
