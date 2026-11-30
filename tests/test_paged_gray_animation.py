import hashlib
import random
import struct

import pytest

from decompassets import formats, rnc
from decompassets.n64 import paged_gray_animation as animation


def synthetic():
    width, height = 48, 40
    data = bytearray()
    for frame in range(8):
        pixels = []
        for y in range(height):
            for x in range(width):
                inside = (x-24)**2/(20**2)+(y-20)**2/((5+2*frame)**2) < 1
                pixels.append(min(15, 1+x//5+y//8) if inside else 0)
        data.extend((pixels[i]<<4)|pixels[i+1] for i in range(0, len(pixels), 2))
    palette = [0x07c1]+[(v<<11)|(v<<6)|(v<<1)|1 for v in range(2, 31, 2)]
    return bytes(data)+struct.pack('>16H', *palette)


def test_requires_unique_stride_silhouettes_and_grayscale_palette():
    raw = synthetic()
    assert animation.infer(raw) == (48, 40, 8)
    wrong = bytearray(raw)
    wrong[-1] = 0
    assert animation.infer(bytes(wrong)) is None
    frame_bytes = 48*40//2
    repeated = raw[:frame_bytes]*8+raw[-32:]
    assert animation.infer(repeated) is None
    random_bytes = random.Random(17).randbytes(len(raw)-32)+raw[-32:]
    assert animation.infer(random_bytes) is None


def test_preview_selects_frame_and_optional_color_key_and_checks_data(monkeypatch):
    raw = synthetic()
    image = bytes(range(200))
    monkeypatch.setattr(animation.runtime_tiled_ci4, '_layout', lambda *_args: dict(end=40))
    monkeypatch.setattr(rnc, 'unpack_chunked', lambda *_args: raw)
    asset = dict(offset=0, size=40, step=2048, width=48, height=40, frames=8, decoded_size=len(raw),
                 source_digest=hashlib.sha256(image[:40]).hexdigest(), decoded_digest=hashlib.sha256(raw).hexdigest(),
                 preview_settings=dict(source='rom', format='auto', offset=0))
    stored = animation.preview(image, asset, {'frame': 7, 'palette': 0})
    transparent = animation.preview(image, asset, {'frame': 7, 'palette': 1})
    assert stored['media'] == 'image' and stored['data_url'] != transparent['data_url']
    assert 'not established' in transparent['details']['note']
    changed = bytearray(image)
    changed[10] ^= 1
    with pytest.raises(formats.AssetError):
        animation.preview(bytes(changed), asset, {'frame': 0})
    with pytest.raises(formats.AssetError):
        animation.preview(image, asset, {'frame': 8})
