"""Scene geometry requires bounded directories, closed lists and verified relocations."""
import struct

import pytest

from decompassets.n64 import chunked_scene_models


def directory(items):
    first = (4*(len(items)+2)+7) & ~7
    offsets = [first]
    for item in items:
        offsets.append(offsets[-1]+len(item))
    header = struct.pack(f'>{len(items)+2}I', len(items), *offsets)
    return header+bytes(first-len(header))+b''.join(items)


def fixture(duplicated=False):
    vertex = struct.Struct('>3hH2h4B')
    points = b''.join(vertex.pack(x, y, z, 0, 0, 0, 255, 255, 255, 255)
                      for x,y,z in ((0, 0, 0), (12, 0, 0), (0, 12, 5)))
    commands = struct.pack('>6I', 0x04000c2f, 0, 0xbf000000, 0x00000204, 0xb8000000, 0)
    reloc = struct.pack('>5I', 12, 1, 4, 2, 0)+bytes(4)
    group = directory([commands, reloc])
    if duplicated:
        group = directory([group, group])
    model = directory([bytes(8), bytes(8), bytes(8), group, struct.pack('>II', 16, 3)+points])
    return directory([directory([model]), directory([bytes(8)])])


def test_local_model_follows_verified_vertex_relocations():
    raw = fixture()
    result, = chunked_scene_models.models(raw)
    assert result['index'] == 0
    assert result['vertices'] == [(0, 0, 0), (12, 0, 0), (0, 12, 5)]
    assert result['faces'] == [(0, 1, 2)]
    assert raw == fixture()


@pytest.mark.parametrize('change', ['kind', 'index', 'pointer', 'unterminated', 'uncovered_load', 'bad_directory'])
def test_damaged_or_unverified_model_is_not_exposed(change):
    raw = bytearray(fixture())
    commands = raw.find(bytes.fromhex('04000c2f00000000'))
    reloc = raw.find(struct.pack('>5I', 12, 1, 4, 2, 0))
    assert commands >= 0 and reloc >= 0
    if change == 'kind':
        struct.pack_into('>I', raw, reloc+12, 1)
    elif change == 'index':
        struct.pack_into('>I', raw, reloc+16, 3)
    elif change == 'pointer':
        struct.pack_into('>I', raw, commands+4, 1)
    elif change == 'unterminated':
        struct.pack_into('>I', raw, commands+16, 0)
    elif change == 'uncovered_load':
        struct.pack_into('>I', raw, commands+8, 0x04000c2f)
    else:
        struct.pack_into('>I', raw, 8, len(raw)+8)
    assert chunked_scene_models.models(bytes(raw)) == []


def test_partial_geometry_discloses_an_unverified_list():
    raw = bytearray(fixture(duplicated=True))
    reloc = raw.find(struct.pack('>5I', 12, 1, 4, 2, 0))
    struct.pack_into('>I', raw, reloc+12, 1)
    result, = chunked_scene_models.models(bytes(raw))
    assert result['partial'] and result['faces'] == [(0, 1, 2)]


def test_geometry_budget_rejects_an_oversized_member(monkeypatch):
    monkeypatch.setattr(chunked_scene_models, '_MAX_FACES', 0)
    assert chunked_scene_models.models(fixture()) == []
