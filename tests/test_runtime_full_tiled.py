"""Tiled-load previews require an entire uniquely matched source image."""
import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import runtime_full_tiled as tiled


def fixture(kind=3, depth=2, width=11):
    height = 18
    row = (width*(4 << depth)+7)//8
    pixels = bytes((index*19+7)%256 for index in range(row*height))
    image = bytes(32)+pixels+bytes(32)
    ram = bytearray(4096)
    ram[0x200:0x200+len(pixels)] = pixels
    fmt = (kind << 21) | (depth << 19)
    line = row//2 if depth == 3 else row
    line = (line+7)//8
    xy = ((width-1)*4 << 12) | (height-1)*4
    commands = [(0xfd000000 | fmt | (width-1),0x80000200),(0xf5000000 | fmt | (line << 9),0x07000000),
                (0xe6000000,0),(0xf4000000,0x07000000 | xy),(0xe7000000,0),
                (0xf5000000 | fmt | (line << 9),0),(0xf2000000,xy)]
    for index, words in enumerate(commands):
        struct.pack_into('>II',ram,0x900+index*8,*words)
    return image,bytes(ram)


@pytest.mark.parametrize('kind,depth,fmt',[(3,2,'ia16'),(0,2,'rgba5551-be'),(0,3,'rgba8888'),
                                           (3,0,'ia4'),(3,1,'ia8'),(4,0,'i4'),(4,1,'i8')])
def test_full_tiled_images_preview_with_the_observed_format(kind,depth,fmt):
    width = 16 if depth == 0 else 11
    image,ram = fixture(kind,depth,width)
    asset, = tiled.regions(image,[ram])
    assert (asset['width'],asset['height'],asset['format']) == (width,18,fmt)
    result = n64.preview(image,asset,{})
    assert result['media'] == 'image' and result['details']['format'] == fmt
    assert result['data_url'].startswith('data:image/png;base64,')


def test_partial_duplicate_and_changed_loads_are_not_claimed():
    image,ram = fixture()
    assert not tiled.regions(image+image,[ram])
    changed = bytearray(ram)
    changed[0x200] ^= 1
    assert not tiled.regions(image,[changed])
    changed = bytearray(ram)
    struct.pack_into('>I',changed,0x900,0xfd70000b)
    assert not tiled.regions(image,[changed])
    asset, = tiled.regions(image,[ram])
    with pytest.raises(AssetError):
        tiled.preview(image[:40],asset,{})
    odd_image,odd_ram = fixture(3,0)
    assert not tiled.regions(odd_image,[odd_ram])


def test_scan_can_be_cancelled():
    image,ram = fixture()
    def stop():
        raise RuntimeError('Stopped')
    with pytest.raises(RuntimeError,match='Stopped'):
        tiled.regions(image,[ram],check=stop)
