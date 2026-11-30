import struct

import pytest

from decompassets import formats
from decompassets.n64 import iguana_textures, preview

from .test_rnc import literal_block


def fixture(mode):
    colors = 32 if mode=='ci4' else 512
    stride = 2 if mode=='ci4' else 4
    record = struct.pack('<9H4I',0,0,0,0,1,2,2,4,2,stride*2,colors,0,colors)
    index = b'x_bitmap : index set'.ljust(32, b'\0')
    header = index+struct.pack('<III',999,34,0)+b'~~~~'
    directory = index+struct.pack('<III',0xcdcdcdcd,34,1)+bytes(228)
    palette = struct.pack('<H',0xf801)+bytes(colors-2)
    pixels = bytes(stride*2)
    decoded = b'!IgUaNa!'+header+record+b'~~~~'+directory+struct.pack('<III',999,1,0)+b'~~~~'+palette+pixels
    packed = literal_block(decoded)[18:]
    return struct.pack('>4sIIH4xH',b'RNC\x81',len(decoded),len(packed)+(len(packed)%2),1,len(packed))+packed+bytes(len(packed)%2)


@pytest.mark.parametrize('mode',['ci4','ci8'])
def test_discover_and_preview_padded_iguana_bitmap(mode):
    image = fixture(mode)
    asset, = iguana_textures.regions(image)
    result = preview(image,asset,{'texture':0})
    assert result['mime']=='image/png'
    assert result['details']['format']==mode
    assert (result['details']['width'],result['details']['height'])==(2,2)
    with pytest.raises(formats.AssetError):
        preview(image,asset,{'texture':1})
    for damaged in (image[:-5],image[:4]+bytes(4)+image[8:]):
        assert iguana_textures.regions(damaged)==[]


def test_paged_iguana_stream_checks_page_lengths_and_uses_even_alignment():
    pages = [bytes(8192), b'final page']
    packed = [literal_block(page)[18:] for page in pages]
    payload = b''.join(page+bytes(len(page)%2) for page in packed)
    header = struct.pack('>4sIIH4x2H',b'RNC\x81',8202,len(payload),2,*(len(page) for page in packed))
    assert iguana_textures.unpack(header+payload,0) == (b''.join(pages),len(header+payload))
    with pytest.raises(ValueError,match='page exceeds'):
        iguana_textures.unpack(header[:-2]+b'\xff\xff'+payload,0)


def indexed_fixture(mode, *, page_size=4096):
    formats_by_mode = {'i4': (290, 16, 0), 'i8': (291, 256, 0),
                       'ci4': (790, 16, 32), 'ci8': (800, 256, 512)}
    fmt, flags, colors = formats_by_mode[mode]
    label = b'x_bitmap : indexed set'.ljust(32, b'\0')
    index = label+struct.pack('<III', 999, 28, 0)+b'~~~~'
    stride = 2 if mode.endswith('4') else 4
    record = struct.pack('<6H4I', fmt, flags, 2, 2, 4, 2, stride*2, colors, 0, colors)
    directory = label+struct.pack('<III', 0xcdcdcdcd, 28, 1)+bytes(228)
    palette = struct.pack('<H', 0xf801)+bytes(colors-2) if colors else b''
    pixels = bytes(stride*2)
    decoded = (b'!IgUaNa!'+index+record+directory+struct.pack('<III', 999, 1, 0)+b'~~~~'
               +palette+pixels+b'byte'+bytes(page_size))
    pages = [decoded[i:i+page_size] for i in range(0, len(decoded), page_size)]
    packed = [literal_block(page)[18:] for page in pages]
    payload = b''.join(page+bytes(len(page)%2) for page in packed)
    header = struct.pack(f'>4sIIH4x{len(packed)}H', b'RNC\x81', len(decoded), len(payload), len(packed),
                         *(len(page) for page in packed))
    return header+payload, decoded


@pytest.mark.parametrize('mode', ['i4', 'i8', 'ci4', 'ci8'])
def test_variable_paged_indexed_bitmaps_preview_with_even_unaligned_container(mode):
    image, decoded = indexed_fixture(mode)
    image = bytes(2)+image
    raw, extent, page = iguana_textures.unpack(image, 2, with_page_size=True)
    assert raw == decoded and page == 4096 and extent == len(image)-2
    asset, = iguana_textures.regions(image)
    assert asset['offset'] == 2 and len(asset['textures']) == 1
    result = preview(image, asset, {'texture':0})
    assert result['mime'] == 'image/png' and result['details']['format'] == mode
    assert (result['details']['width'], result['details']['height']) == (2, 2)


@pytest.mark.parametrize('damage', ['format', 'size', 'palette', 'footer', 'trailer'])
def test_indexed_layout_rejects_inconsistent_records(damage):
    _, raw = indexed_fixture('ci4')
    data = bytearray(raw)
    index = data.find(iguana_textures._INDEXED_INDEX)+len(iguana_textures._INDEXED_INDEX)
    marker = data.find(iguana_textures._INDEXED_DATA, index)
    if damage == 'format':data[index:index+2] = bytes(2)
    elif damage == 'size':data[index+12:index+16] = bytes(4)
    elif damage == 'palette':data[index+20:index+24] = bytes.fromhex('04000000')
    elif damage == 'footer':data[marker+272:marker+276] = bytes(4)
    else:data[marker+288+32+4:marker+288+32+8] = b'bad!'
    assert not iguana_textures.layout(bytes(data))
