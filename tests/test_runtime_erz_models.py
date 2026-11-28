"""Compressed geometry requires both checked data and observed vertices."""

import pytest

from decompassets import archives, formats, n64
from decompassets.n64 import runtime_erz_models, runtime_packed_graphics

from .test_rnc import literal_block
from .test_runtime_zip_models import fixture


def source(**kwargs):
    image, ram = fixture(**kwargs)
    member = archives.zip_members(image)[0]
    data = archives.member_bytes(image, member)
    return bytes(0x102) + b'ERZ' + literal_block(data)[3:], ram


def test_checked_block_and_captured_vertices_preview():
    image, ram = source()
    assets = runtime_packed_graphics.regions(image, [ram])
    asset = next(a for a in assets if a.get('layout') == runtime_erz_models.LAYOUT)
    result = n64.preview(image, asset, {})
    assert len(result['vertices']) == 4 and result['triangles'] == 3
    damaged = bytearray(image)
    damaged[-1] ^= 1
    with pytest.raises(formats.AssetError):
        n64.preview(bytes(damaged), asset, {})
    changed = bytearray(ram)
    changed[0x102] ^= 1
    assert not any(a.get('layout') == runtime_erz_models.LAYOUT
                   for a in runtime_packed_graphics.regions(image, [bytes(changed)]))


@pytest.mark.parametrize('case', ['planar', 'oblique', 'duplicate', 'invalid_slot', 'short', 'unused'])
def test_unproven_geometry_is_not_exposed(case):
    image, ram = source(**{case: True})
    assert not any(a.get('layout') == runtime_erz_models.LAYOUT
                   for a in runtime_packed_graphics.regions(image, [ram]))
