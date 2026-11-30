import base64

import pytest

from decompassets import formats
from decompassets.n64 import runtime_chunked_scene_models as models
from decompassets.n64 import runtime_scene_textures as textures


def png(value):
    data = formats._png(2, 2, bytes([value, 0, 0, 255])*4)
    return 'data:image/png;base64,'+base64.b64encode(data).decode()


def test_scene_materials_are_selectable_and_preview_rechecks_link(monkeypatch):
    source = dict(layout=models.LAYOUT, offset=10, size=4,
                  meshes=[dict(index=0), dict(index=0, pose={}), dict(index=1)])
    images = [[png(20), png(30)], [png(30), png(40)]]
    monkeypatch.setattr(models, 'preview', lambda _image, _asset, choice:
                        dict(materials=[dict(image=value, name='CI4 2×2') for value in images[choice['mesh']]]))
    banks = textures.regions(bytes(32), [source])
    assert len(banks) == 1
    bank = banks[0]
    assert len(bank['model_source']['meshes']) == 2
    assert bank['texture_count'] == 3
    assert textures.preview(bytes(32), bank, {'texture': 2})['data_url'] == png(40)
    bank['textures'][2]['preview_settings']['format'] = 'ci8'
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(32), bank, {'texture': 2})
    bank['textures'][2]['preview_settings']['format'] = 'ci4'
    bank['textures'][2]['material'] = -1
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(32), bank, {'texture': 2})
    bank['textures'][2]['material'] = 1
    images[1][1] = png(50)
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(32), bank, {'texture': 2})
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(32), bank, {'texture': 3})


def test_bad_png_is_not_promoted(monkeypatch):
    source = dict(layout=models.LAYOUT, offset=0, size=4, meshes=[dict(index=0)])
    monkeypatch.setattr(models, 'preview', lambda *_args: dict(materials=[dict(image='not a PNG')]))
    assert textures.regions(bytes(4), [source]) == []
