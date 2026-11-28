"""Complete non-indexed images identified by captured tiled RDP loads."""
import re
import struct

from .. import formats

LAYOUT = 'runtime-full-tiled-image'
_COMMAND = struct.Struct('>II')
_LOAD = re.compile(rb'\xfd.{7}\xf5.{7}\xe6.{7}\xf4.{7}\xe7.{7}\xf5.{7}\xf2.{7}', re.DOTALL)
_FORMATS = {(0,2):'rgba5551-be', (0,3):'rgba8888', (3,0):'ia4', (3,1):'ia8',
            (3,2):'ia16', (4,0):'i4', (4,1):'i8'}


def regions(image, snapshots, *, check=lambda: None):
    """Match complete source images, not just a tile or a coincidental prefix."""
    captures = {}
    for ram in snapshots:
        for match in _LOAD.finditer(ram):
            check()
            if match.start() % 8:
                continue
            source, load, sync, block, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
            kind, depth = (tile[0] >> 21) & 7, (tile[0] >> 19) & 3
            fmt = _FORMATS.get((kind,depth))
            if (not fmt or sync != (0xe6000000,0) or pipe != (0xe7000000,0)
                    or block[0] != 0xf4000000 or bounds[0] != 0xf2000000
                    or (source[0] & 0x00f80000) != (load[0] & 0x00f80000)
                    or (source[0] & 0x00f80000) != (tile[0] & 0x00f80000)
                    or load[1] >> 24 != block[1] >> 24 or tile[1] >> 24 != bounds[1] >> 24
                    or (block[1] & 0xffffff) != (bounds[1] & 0xffffff)
                    or block[1] & 0x003003):
                continue
            width, height = ((bounds[1] >> 14) & 1023)+1, ((bounds[1] >> 2) & 1023)+1
            if (width != (source[0] & 0xfff)+1 or not 1 <= width <= 1024 or not 1 <= height <= 1024
                    or depth == 0 and width % 2):
                continue
            row = (width*(4 << depth)+7)//8
            line = row//2 if depth == 3 else row
            if (tile[0] >> 9 & 511)*8 != (line+7)//8*8:
                continue
            size = row*height
            pointer = source[1]
            if 0x80000000 <= pointer < 0xc0000000:
                pointer &= 0x1fffffff
            if not 128 <= size <= 65536 or pointer+size > len(ram):
                continue
            pixels = bytes(ram[pointer:pointer+size])
            if len(set(pixels)) < 4:
                continue
            captures.setdefault((fmt,width,height,pixels),None)
            if len(captures) >= 1024:
                break
        if len(captures) >= 1024:
            break
    found = {}
    for fmt,width,height,pixels in captures:
        check()
        offset = image.find(pixels)
        if offset < 0 or image.find(pixels,offset+1) >= 0:
            continue
        key = (offset,fmt,width,height)
        found[key] = dict(offset=offset,size=len(pixels),kind='image',media='image',layout=LAYOUT,
                          confidence='validated',label=f'{fmt.upper()} {width}×{height} · captured tile',
                          format=fmt,width=width,height=height,
                          preview_settings=dict(source='rom',format='auto',offset=offset,width=width,height=height),
                          reason='A captured full-image tiled load gives the format and dimensions; '
                                 'the complete source pixels uniquely match the cartridge.')
    return list(found.values())


def preview(image, asset, selection):
    offset, size = asset['offset'],asset['size']
    if not 0 <= offset <= len(image)-size:
        raise formats.AssetError('The captured image changed. Scan ROM Explorer again.')
    result = formats.preview(image,dict(format=asset['format'],width=asset['width'],height=asset['height'],offset=offset))
    result['details']['note'] = asset['reason']
    result['settings'] = asset['preview_settings']
    return result
