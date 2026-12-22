"""Synthetic multi-view models in a size-prefixed asset directory."""

import struct
import zlib

from decompassets.n64 import rare_assets


def fixture():
    model = bytearray(208)
    model[:4] = rare_assets.MODEL
    struct.pack_into('>H', model, 8, 56)
    struct.pack_into('>II', model, 12, 88, 136)
    struct.pack_into('>IH', model, 56, 32, 1)
    struct.pack_into('>IH2xBB', model, 64, 0, 4, 2, 2)
    model[80:88] = b'\xff\xff'*4
    struct.pack_into('>10I', model, 88, 4, 0, 0x06000000, 0x03000000,
                     0x04000c2f, 0x01000000, 0xbf000000, 0x00000204, 0xb8000000, 0)
    struct.pack_into('>H', model, 156, 3)
    for index, (x, y) in enumerate(((0, 0), (1, 0), (0, 1))):
        struct.pack_into('>hh', model, 160+index*16, x, y)
    encoder = zlib.compressobj(wbits=-15)
    packed = b'\x11\x72'+len(model).to_bytes(4,'big')+encoder.compress(model)+encoder.flush()
    table = struct.pack('>II', 17, 0xffffffff)
    table += b''.join(struct.pack('>IHH', index*len(packed), 1, 0) for index in range(17))
    return table+packed*16


def test_directory_member_supports_texture_and_model_views():
    image = fixture()
    _, model, texture, *_ = rare_assets.regions(image)
    assert model['offset'] == texture['offset']
    assert rare_assets.preview(image, model, {})['triangles'] == 1
    assert rare_assets.preview(image, texture, {})['mime'] == 'image/png'
    assert not rare_assets.regions(image[:-1])



def test_f3dex2_vertex_store_uses_count_in_the_model_header():
    model = bytearray(208)
    model[:4] = rare_assets.MODEL
    struct.pack_into('>II', model, 12, 88, 136)
    struct.pack_into('>H', model, 0x46, 3)
    struct.pack_into('>10I', model, 88, 4, 0, 0xde000000, 0x03000000,
                     0x01003006, 0x01000000, 0x05000204, 0, 0xdf000000, 0)
    for index, (x, y) in enumerate(((0, 0), (1, 0), (0, 1))):
        struct.pack_into('>hh', model, 160+index*16, x, y)
    asset = rare_assets.mesh_region(1,0,len(model),model,modern=True)
    assert asset['layout'] == rare_assets.SEQUEL_MESH
    assert rare_assets.mesh_preview(model,asset,{})['triangles'] == 1
    struct.pack_into('>H', model, 0x46, 2)
    assert rare_assets.mesh_region(1,0,len(model),model,modern=True) is None


def test_every_compressed_slot_and_the_directory_are_accounted_for():
    image = fixture()
    plain = b'THE END\0'
    encoder = zlib.compressobj(wbits=-15)
    member = b'\x11\x72'+len(plain).to_bytes(4, 'big')+encoder.compress(plain)+encoder.flush()
    count = 18
    size = len(image)
    rows = list(struct.iter_unpack('>IHH', image[8:8+8*17]))
    slot = (size-8-8*17)//16
    table = struct.pack('>II', count, 0xffffffff)
    offsets = [row[0] for row in rows[:16]]+[16*slot, 16*slot+len(member)]
    table += b''.join(struct.pack('>IHH', offset, 1, 0) for offset in offsets)
    image = table+image[8+8*17:]+member
    found = rare_assets.regions(image)
    directory = found[0]
    assert (directory['offset'], directory['size']) == (0, 8+8*count)
    extra = [r for r in found if r['layout'] == rare_assets.MEMBER]
    assert [r['expanded_bytes'] for r in extra] == [len(plain)]
    assert extra[0]['offset']+extra[0]['size'] == len(image)
    assert rare_assets.preview(image, extra[0], {})['fields']['Unpacked bytes'] == len(plain)


def test_streams_outside_the_directory_count_only_when_they_fill_their_declared_size():
    plain = bytes(range(64))
    encoder = zlib.compressobj(wbits=-15)
    packed = b'\x11\x72'+len(plain).to_bytes(4, 'big')+encoder.compress(plain)+encoder.flush()
    short = packed[:2]+(65).to_bytes(4, 'big')+packed[6:]
    image = fixture()+bytes(8)+short+bytes(8)+packed+plain
    found = [r for r in rare_assets.regions(image) if r['label'] in ('Packed program image', 'Compressed stream')]
    assert [(r['label'], r['size']) for r in found] == [('Packed program image', len(packed))]
