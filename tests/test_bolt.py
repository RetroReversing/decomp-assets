"""Synthetic BOLT members covering exact decode, catalog bounds and preview dispatch."""

import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import bolt, bolt_audio


def archive(records):
    header = b'BOLT'+bytes((1,2,3,0,4,5,100,1))+bytes(4)
    stored = sum(len(data) for _,data in records)
    root = bolt.ENTRY.pack(8,0,0,len(records),stored,32,0)
    leaves = []
    at = 32+16*len(records)
    for index,(kind,data) in enumerate(records,1):
        leaves.append(bolt.ENTRY.pack(8,0,0,kind,len(data),at,index))
        at += len(data)
    return header+root+b''.join(leaves)+b''.join(data for _,data in records)


def model():
    image = bytearray(136)
    struct.pack_into('>I',image,4,len(image))
    struct.pack_into('>4I',image,24,64,3,112,3)
    for i,(x,y) in enumerate(((0,0),(1,0),(0,1))):
        struct.pack_into('>hh',image,64+16*i,x,y)
    struct.pack_into('>6I',image,112,0x01003006,64,0x05000204,0,0xdf000000,0)
    return image


def test_bolt_lzss_checks_exact_output_and_overlapping_copies():
    data = b'\x81AB\x11'
    assert bolt.inflate(data,5) == (b'ABABA',4)
    assert bolt.inflate(data,4) is None
    assert bolt.inflate(data[:-1],5) is None
    assert bolt.inflate(b'\x00',2) is None


def test_bolt_dispatches_bounded_texture_geometry_and_voice():
    voice = struct.pack('>HHII',0x0210,16384,2,0)+b'\x18\x00'
    image = archive([(8,bytes(2048)),(26,model()),(25,voice)])
    texture, mesh, audio = bolt.regions(image)
    assert n64.preview(image,texture,{})['details']['width'] == 32
    assert n64.preview(image,mesh,{})['triangles'] == 1
    assert n64.preview(image,audio,{})['mime'] == 'audio/wav'
    assert not bolt.regions(image[:-1])
    assert struct.unpack('<4h',bolt_audio.pcm(voice[12:],2)) == (96,64,96,128)


def test_bolt_voice_uses_the_recorded_sample_rate():
    voice = struct.pack('>HHII', 0x0010, 11025, 2, 0)+b'\x18\x00'
    image = archive([(25, voice)])
    row, = bolt.regions(image)
    assert row['samples'][0]['rate'] == 11025
    assert n64.preview(image, row, {})['details']['rate'] == 11025
    for damaged in (voice[:2]+b'\x00\x00'+voice[4:], voice[:-1], voice[:11]+b'\x01'+voice[12:]):
        assert bolt_audio.voice(damaged) is None


def test_bolt_tim_image_requires_complete_palette_and_pixels():
    palette = b''.join(struct.pack('<H', value) for value in range(16))
    tim = (struct.pack('<II', 0x10, 8) + struct.pack('<I4H', 44, 0, 0, 16, 1) + palette
           + struct.pack('<I4H', 16, 0, 0, 1, 2) + b'\x10\x32\x54\x76')
    image = archive([(10, tim)])
    row, = bolt.regions(image)
    assert row['layout'] == bolt.TIM and (row['width'], row['height']) == (4, 2)
    preview = n64.preview(image, row, {})
    assert preview['data_url'].startswith('data:image/png;base64,')
    assert preview['details']['format'] == 'ci4'
    damaged = bytearray(image)
    damaged[-5] ^= 1  # image height no longer fits the member
    assert bolt.regions(damaged)[0]['layout'] != bolt.TIM


def test_bolt_tim_palette_rows_are_selectable_and_bounded():
    palettes = struct.pack('<16H', *range(16))+struct.pack('<16H', *range(16,32))
    tim = (struct.pack('<II', 0x10, 8) + struct.pack('<I4H', 76, 0, 0, 16, 2) + palettes
           + struct.pack('<I4H', 16, 0, 0, 1, 2) + b'\x10\x32\x54\x76')
    image = archive([(10, tim)])
    row, = bolt.regions(image)
    assert row['palettes'] == 2
    first = n64.preview(image, row, {'palette': 0})
    second = n64.preview(image, row, {'palette': 1})
    assert first['data_url'] != second['data_url'] and second['settings']['palette'] == 1
    with pytest.raises(AssetError):
        n64.preview(image, row, {'palette': 2})
    assert bolt.tim_image(tim[:-1]) is None


def test_bolt_tim_sequence_previews_each_complete_image():
    palette = struct.pack('<16H', *range(16))
    tim = (struct.pack('<II', 0x10, 8) + struct.pack('<I4H', 44, 0, 0, 16, 1) + palette
           + struct.pack('<I4H', 16, 0, 0, 1, 2) + b'\x10\x32\x54\x76')
    other = tim[:-4]+b'\x01\x23\x45\x67'
    image = archive([(10, tim+other)])
    row, = bolt.regions(image)
    assert row['texture_count'] == 2
    first = n64.preview(image, row, {'texture': 0})
    second = n64.preview(image, row, {'texture': 1})
    assert first['data_url'] != second['data_url'] and second['settings']['texture'] == 1
    with pytest.raises(AssetError):
        n64.preview(image, row, {'texture': 2})
    assert not bolt.tim_sequence(tim+other[:-1])


def test_bolt_rgba_image_checks_header_and_exact_pixel_size():
    pixels = b'\xf8\x01\x07\xc1\x00\x3f\xff\xff'
    data = struct.pack('>8H', 7, 15, 0, 0, 2, 2, 0, 0)+pixels
    image = archive([(18, data)])
    row, = bolt.regions(image)
    assert row['layout'] == bolt.RGBA and (row['width'],row['height']) == (2,2)
    assert n64.preview(image,row,{})['details']['width'] == 2
    assert bolt.rgba_image(data[:-1],18) is None
    assert bolt.rgba_image(data,10) is None
    assert bolt.rgba_image(struct.pack('>8H',7,16,0,0,2,2,0,0)+pixels,18) is None
