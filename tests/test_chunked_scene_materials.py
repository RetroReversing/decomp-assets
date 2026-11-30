"""Textured scene previews preserve per-corner UV and decline unsafe bindings."""
import struct

import pytest

from decompassets.n64 import chunked_scene_materials as materials
from decompassets.n64 import chunked_scene_models as scene

from .test_chunked_scene_models import directory


def fixture(solid=False,ci8=False,two=False):
    # A standard F3DEX material loading one 64x64 CI4 tile and its palette.
    commands = [(0xfd500000,0), (0xf5500000,0x07080200), (0xe6000000,0),
                (0xf3000000,0x073ff200), (0xe7000000,0), (0xf5400800,0x00080200),
                (0xf2000000,0x000fc0fc), (0xba000e02,0x00008000), (0xfd100000,0),
                (0xe8000000,0), (0xf5000100,0x07000000), (0xe6000000,0),
                (0xf0000000,0x0703c000), (0xe7000000,0), (0xbb000001,0xffffffff),
                (0xb8000000,0)]
    if ci8:
        commands[3] = (0xf3000000,0x071ff200)
        commands[5] = (0xf5480800,0x00080200)
        commands[6] = (0xf2000000,0x0007c07c)
        commands[12] = (0xf0000000,0x073fc000)
    cmd = b''.join(struct.pack('>2I',*pair) for pair in commands)
    reloc = struct.pack('>8I',12,2,4,0,0,68,1,0)
    if solid:
        cmd = struct.pack('>8I',0xbb000000,0,0xfc327e64,0xfffff7fb,0xfa000000,0x2070c0ff,0xb8000000,0)
        reloc = bytes(8)
    material = directory([cmd,reloc])
    vtx = struct.Struct('>3hH2h4B')
    points = b''.join(vtx.pack(x,y,z,0,0,0,255,255,255,255)
                      for x,y,z in ((0,0,0),(12,0,0),(0,12,5)))
    geometry = struct.pack('>10I',0x04000c2f,0,0xbf000000,0x00000204,
                           0xb2140002,0x00200040,0xbf000000,0x00000204,0xb8000000,0)
    patches = struct.pack('>5I',12,1,4,2,0)+bytes(4)
    group = directory([bytes(8),directory([geometry,patches])])
    if two:
        group = directory([group,directory([struct.pack('>2I',1,0),directory([geometry,patches])])])
    member = directory([bytes(8),bytes(8),directory([material,material] if two else [material]),
                        group,struct.pack('>II',16,3)+points])
    pixels = bytes(range(256))*(4 if ci8 else 8)
    palette = bytes(range(256))*2 if ci8 else bytes(range(32))
    texture = directory([struct.pack('>2I',len(pixels),1)+pixels,struct.pack('>2I',len(palette),1)+palette])
    raw = directory([directory([member]),directory([texture])])
    block = dict(size=len(raw),chunk_bytes=512,chunks=[(0,0)]*((len(raw)+511)//512))
    return raw,member,block


def decoder(monkeypatch,raw):
    monkeypatch.setattr(materials.rnc,'unpack_chunked',lambda _image,_block,lo,hi:raw[lo:hi])


def test_per_corner_uv_changes_and_texture_are_preserved(monkeypatch):
    raw,member,block = fixture()
    decoder(monkeypatch,raw)
    neutral = scene._member(member,0,len(member),0,lambda:None)
    result = materials.preview(b'',block,member,neutral)
    assert result and len(result['materials']) == 1 and not result['partial']
    assert result['vertices'] == neutral['vertices']
    assert [surface['indices'] for surface in result['surfaces']] == neutral['faces']
    assert result['materials'][0]['image'].startswith('data:image/png;base64,')
    assert len(result['surfaces']) == 2
    assert result['surfaces'][0]['uv'][1] == [0,0]
    assert result['surfaces'][1]['uv'][1] == [32/(32*64),64/(32*64)]
    assert all(surface['material'] == 0 for surface in result['surfaces'])


def test_invalid_material_reference_keeps_neutral_geometry(monkeypatch):
    raw,member,block = fixture()
    decoder(monkeypatch,raw)
    broken = bytearray(member)
    relocation = broken.find(struct.pack('>8I',12,2,4,0,0,68,1,0))
    assert relocation >= 0
    struct.pack_into('>I',broken,relocation+16,9999)
    neutral = scene._member(broken,0,len(broken),0,lambda:None)
    assert neutral and materials.preview(b'',block,bytes(broken),neutral) is None


def test_ci8_material_uses_its_full_palette_and_tile_dimensions(monkeypatch):
    raw,member,block = fixture(ci8=True)
    decoder(monkeypatch,raw)
    neutral = scene._member(member,0,len(member),0,lambda:None)
    result = materials.preview(b'',block,member,neutral)
    assert result and result['materials'][0]['name'] == 'CI8 32×32'
    assert all(surface['material'] == 0 for surface in result['surfaces'])


def test_one_invalid_material_does_not_hide_other_materials(monkeypatch):
    raw,member,block = fixture(two=True)
    decoder(monkeypatch,raw)
    broken = bytearray(member)
    pattern = struct.pack('>8I',12,2,4,0,0,68,1,0)
    first = broken.find(pattern)
    second = broken.find(pattern,first+len(pattern))
    assert first >= 0 and second >= 0
    struct.pack_into('>I',broken,second+16,9999)
    neutral = scene._member(broken,0,len(broken),0,lambda:None)
    result = materials.preview(b'',block,bytes(broken),neutral)
    assert result and result['partial'] and len(result['materials']) == 1
    assert [surface['material'] for surface in result['surfaces']] == [0,0,None,None]


def test_chunk_reader_caches_cross_chunk_reads(monkeypatch):
    raw = bytes(range(251))*8
    block = dict(size=len(raw),chunk_bytes=512,chunks=[(0,0)]*4)
    calls = []
    def unpack(_image,_block,lo,hi):
        calls.append((lo,hi))
        return raw[lo:hi]
    monkeypatch.setattr(materials.rnc,'unpack_chunked',unpack)
    reader = materials._Reader(b'',block)
    assert reader.read(500,530) == raw[500:530]
    assert reader.read(490,520) == raw[490:520]
    assert calls == [(0,512),(512,1024)]


@pytest.mark.parametrize('combine', [bytes.fromhex('fc327e64fffff7fb'), bytes.fromhex('fcfffffffffdf6fb')])
def test_untextured_primitive_color_uses_vertex_colors(monkeypatch,combine):
    raw,member,block = fixture(solid=True)
    decoder(monkeypatch,raw)
    member = member.replace(bytes.fromhex('fc327e64fffff7fb'),combine,1)
    neutral = scene._member(member,0,len(member),0,lambda:None)
    result = materials.preview(b'',block,member,neutral)
    assert result and not result['materials'] and not result['partial']
    assert all(surface['colors'] == [[32,112,192,255]]*3 for surface in result['surfaces'])
    assert all(surface['material'] is None for surface in result['surfaces'])
    changed = member.replace(combine, bytes.fromhex('fc327e64fffff7fa'),1)
    assert materials.preview(b'',block,changed,scene._member(changed,0,len(changed),0,lambda:None)) is None


def test_texture_coordinate_modification_is_per_cache_slot():
    vertex = struct.Struct('>3hH2h4B')
    vertices = (vertex.pack(0,0,0,0,5,6,255,255,255,255)
                +vertex.pack(12,0,0,0,7,8,255,255,255,255))
    commands = struct.pack('>12I',0x0400040f,0,0x0402040f,0,0x0404040f,0,
                           0xb2140002,0x00200040,0xbf000000,0x00000204,0xb8000000,0)
    reloc = struct.pack('>11I',12,3,4,2,0,12,2,0,20,2,1)+bytes(4)
    raw = commands+reloc
    faces = materials._faces(raw,(0,len(commands)),(len(commands),len(raw)),vertices)
    assert faces == [((0,(5,6)),(0,(32,64)),(1,(7,8)))]
