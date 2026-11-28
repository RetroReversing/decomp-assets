"""Captured CI4 loads matched to nibble-swapped pixels in LZO BLOCK resources."""
import re
import struct

from .. import formats, lzo1x
from .paired_resource_textures import _COMMAND, _LOAD, _PALETTE

LAYOUT = 'runtime-lzo-block-ci4'
MAX_PACKED = 1024 * 1024
MAX_OUTPUT = 512 * 1024
MAX_CANDIDATES = 256
MAX_OBSERVATIONS = 256
_SWAP = bytes(((value & 15) << 4) | (value >> 4) for value in range(256))


def _palette(data):
    """The observed loader quantizes RGBA8888 to the N64's RGBA5551 palette."""
    if len(data) != 64:
        return b''
    out = bytearray()
    for red, green, blue, alpha in struct.iter_unpack('4B',data):
        color = ((red >> 3) << 11) | ((green >> 3) << 6) | ((blue >> 3) << 1) | (alpha >= 17)
        out.extend(color.to_bytes(2,'big'))
    return bytes(out)


def _observed(ram, check):
    result = []
    for match in _LOAD.finditer(ram):
        check()
        at = match.start()
        if at % 8:
            continue
        source, load, sync, block, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
        if ((source[0] >> 21 & 7,source[0] >> 19 & 3) != (2,2)
                or (tile[0] >> 21 & 7,tile[0] >> 19 & 3) != (2,0)
                or sync != (0xe6000000,0) or pipe != (0xe7000000,0)
                or load[1] >> 24 != block[1] >> 24 or tile[1] >> 24 != bounds[1] >> 24
                or (tile[1] >> 20) & 15 or bounds[1] & 0x003003):
            continue
        width, height = ((bounds[1] >> 14) & 1023)+1, ((bounds[1] >> 2) & 1023)+1
        if width % 2 or not 8 <= width <= 512 or not 1 <= height <= 512:
            continue
        size = width//2*height
        if (not 128 <= size <= 65536 or ((block[1] >> 12 & 0xfff)+1)*16 < size*8
                or (tile[0] >> 9 & 511)*8 != width//2):
            continue
        palette = _PALETTE.match(ram,match.end())
        if not palette or palette.end()+8 > len(ram) or _COMMAND.unpack_from(ram,palette.end()) != (0xe7000000,0):
            continue
        commands = list(_COMMAND.iter_unpack(palette[0]))
        if (((commands[-1][1] >> 14) & 1023)+1 != 16
                or commands[2][1] >> 24 != commands[-1][1] >> 24):
            continue
        pixel_ptr, palette_ptr = source[1], commands[0][1]
        if 0x80000000 <= pixel_ptr < 0xc0000000:
            pixel_ptr &= 0x1fffffff
        if 0x80000000 <= palette_ptr < 0xc0000000:
            palette_ptr &= 0x1fffffff
        if pixel_ptr+size > len(ram) or palette_ptr+32 > len(ram):
            continue
        pixels = bytes(ram[pixel_ptr:pixel_ptr+size]).translate(_SWAP)
        colors = bytes(ram[palette_ptr:palette_ptr+32])
        if len(set(pixels)) < 8 or len(set(colors)) < 4:
            continue
        result.append(dict(pixels=pixels, colors=colors, width=width, height=height))
        if len(result) >= MAX_OBSERVATIONS:
            break
    return result


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    """Match observed pixels and converted adjacent palettes to bounded LZO resources."""
    observations = []
    for ram in snapshots:
        observations.extend(_observed(ram,check)[:MAX_OBSERVATIONS-len(observations)])
        if len(observations) >= MAX_OBSERVATIONS:
            break
    if not observations:
        return []
    found = {}
    starts = set()
    for match in re.finditer(b'BLOCK\0',image):
        check()
        for shift in (1,2):
            start = match.start()-shift
            if start < 0 or start in starts:
                continue
            starts.add(start)
            if len(starts) > MAX_CANDIDATES:
                break
            progress(dict(phase='Checking captured LZO textures',done=len(starts)))
            try:
                data, used = lzo1x.unpack(memoryview(image)[start:start+MAX_PACKED],limit=MAX_OUTPUT)
            except ValueError:
                continue
            if (len(data) < 36 or data[:6] != b'BLOCK\0'
                    or int.from_bytes(data[32:36],'big') != len(data)):
                continue
            textures = {}
            for item in observations:
                pixels, colors = item['pixels'], item['colors']
                offset = checked = 0
                while (offset := data.find(pixels,offset)) >= 0:
                    check()
                    checked += 1
                    if checked > 1024:
                        break
                    pal = offset+len(pixels)
                    if pal+64 <= len(data) and _palette(data[pal:pal+64]) == colors:
                        key = (offset,item['width'],item['height'])
                        textures[key] = dict(pixel_offset=offset,palette_offset=pal,
                                             width=item['width'],height=item['height'],frames=1,palettes=1,
                                             palette_entries=[16],
                                             levels=[dict(width=item['width'],height=item['height'])],
                                             preview_settings=dict(format='ci4',offset=offset,
                                                                   width=item['width'],height=item['height']))
                    offset += 1
                    if len(textures) >= 256:
                        break
            if textures:
                first = next(iter(textures.values()))
                found[start] = dict(offset=start,size=used,kind='image',media='image',layout=LAYOUT,
                                    confidence='validated',label='CI4 tiles in a captured LZO resource',
                                    textures=list(textures.values()),width=first['width'],height=first['height'],
                                    preview_settings=dict(source='rom',format='auto',offset=start,texture=0,
                                                          display_format='CI4',width=first['width'],height=first['height']),
                                    reason='Captured texture pixels and palette match decoded resource data after '
                                           'the observed nibble and color conversion. Other resources may contain the '
                                           'same pixels and colors; the loaded copy is not established.')
        if len(starts) > MAX_CANDIDATES:
            break
    return list(found.values())


def preview(image, asset, selection):
    start, size = asset['offset'],asset['size']
    if not 0 <= start <= len(image)-size or size > MAX_PACKED:
        raise formats.AssetError('The LZO resource changed. Scan ROM Explorer again.')
    try:
        data, used = lzo1x.unpack(memoryview(image)[start:start+size],limit=MAX_OUTPUT)
    except ValueError:
        raise formats.AssetError('The LZO resource changed. Scan ROM Explorer again.') from None
    if used != size or len(data) < 36 or data[:6] != b'BLOCK\0' or int.from_bytes(data[32:36],'big') != len(data):
        raise formats.AssetError('The LZO resource changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('texture',0),'Texture',0,len(asset['textures'])-1)
    item = asset['textures'][index]
    width,height,offset,pal = (item[key] for key in ('width','height','pixel_offset','palette_offset'))
    count = width//2*height
    if width % 2 or min(width,height,offset,pal) < 0 or offset+count > len(data) or pal+64 > len(data):
        raise formats.AssetError('The captured tile is outside the LZO resource. Scan ROM Explorer again.')
    pixels = data[offset:offset+count].translate(_SWAP)
    colors = _palette(data[pal:pal+64])
    result = formats.preview(pixels+colors,dict(format='ci4',width=width,height=height,offset=0,
                                                palette_offset=len(pixels),palette_format='rgba5551-be'))
    result['details']['note'] = asset['reason']
    result['settings'] = dict(source='rom',format='auto',offset=start,texture=index)
    return result
