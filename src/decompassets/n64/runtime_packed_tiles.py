"""Captured CI4 tiles in length-prefixed, byte-coded resources."""

import re
import struct

from .. import formats

LAYOUT = 'runtime-byte-packed-ci4'
MAX_EXPANDED = 128 * 1024 * 1024
MAX_RESOURCE = 1024 * 1024
MAX_CANDIDATES = 8192
MAX_OBSERVATIONS = 256
_TILE = re.compile(rb'\xfd.{7}\xf5.{7}\xe6.{7}\xf4.{7}\xe7.{7}\xf5.{7}\xf2.{7}', re.DOTALL)
_PALETTE = re.compile(rb'\xfd\x10\x00\x00.{4}\xe8.{7}\xf5.{7}\xe6.{7}\xf0.{7}\xe7.{7}\xba\x00\x0e\x02.{4}', re.DOTALL)
_COMMAND = struct.Struct('>II')


def unpack(data, *, budget=None):
    """Decode one declared resource, rejecting truncated or unbounded streams."""
    if len(data) < 8 or int.from_bytes(data[:4], 'big') != len(data):
        return None
    out = bytearray()
    at = 4
    def charge(size):
        if budget is not None:
            if size > budget[0]:
                budget[0] = 0
                raise ValueError('Packed scan budget exhausted')
            budget[0] -= size
    try:
        while at < len(data):
            command = data[at]
            at += 1
            op, count = command & 7, command >> 3
            if op < 4:
                if not count:
                    count = data[at]
                    at += 1
                    if count:
                        count += 31
                    else:
                        if at+2 > len(data):
                            return None
                        count = int.from_bytes(data[at:at+2], 'little')
                        at += 2
                if not count or len(out)+count > MAX_RESOURCE:
                    return None
                charge(count)
                if op == 0:
                    if at+count > len(data):
                        return None
                    out.extend(data[at:at+count])
                    at += count
                elif op == 1:
                    out.extend(bytes([data[at]])*count)
                    at += 1
                else:
                    size = 1 if op == 2 else 2
                    if at+size > len(data):
                        return None
                    distance = int.from_bytes(data[at:at+size], 'little')
                    at += size
                    if not 0 < distance <= len(out):
                        return None
                    for _ in range(count):
                        out.append(out[-distance])
            elif op in (4, 5, 6):
                if op == 5 and not count:
                    if any(data[at:]) or len(out) < 36:
                        return None
                    if (out[:4] != bytes(4) or int.from_bytes(out[12:16], 'big') != 36
                            or int.from_bytes(out[32:36], 'big') != len(out)):
                        return None
                    return bytes(out)
                if len(out) < 2 or len(out)+2 > MAX_RESOURCE:
                    return None
                charge(2)
                value = int.from_bytes(out[-2:], 'little') + (count if op == 4 else -count if op == 5 else count+32)
                out.extend((value & 0xffff).to_bytes(2, 'little'))
            else:
                if count >= len(out) or len(out) >= MAX_RESOURCE:
                    return None
                charge(1)
                out.append(out[-count-1])
    except (IndexError, ValueError):
        return None
    return None


def _captured(ram, check):
    observations = []
    for match in _TILE.finditer(ram):
        check()
        at = match.start()
        if at % 8:
            continue
        source, load, sync, tileload, pipe, tile, bounds = _COMMAND.iter_unpack(match[0])
        if ((source[0] >> 21 & 7, source[0] >> 19 & 3) != (2, 1)
                or (tile[0] >> 21 & 7, tile[0] >> 19 & 3) != (2, 0)
                or sync != (0xe6000000, 0) or pipe != (0xe7000000, 0)
                or load[1] >> 24 != tileload[1] >> 24 or tile[1] >> 24 != bounds[1] >> 24
                or (tile[1] >> 20) & 15):
            continue
        width = (source[0] & 0xfff)+1
        left, top = ((tileload[0] >> 12) & 0xfff)//4, (tileload[0] & 0xfff)//4
        right, bottom = ((tileload[1] >> 12) & 0xfff)//4, (tileload[1] & 0xfff)//4
        tw, th = (right-left+1)*2, bottom-top+1
        if (not 8 <= width <= 512 or not 0 <= left <= right < width or not 0 <= top <= bottom < 512
                or tw != ((bounds[1] >> 14) & 1023)+1 or th != ((bounds[1] >> 2) & 1023)+1
                or tileload[0] & 0x003003 or tileload[1] & 3
                or (tileload[1] >> 12) & 3 not in (0, 2)):
            continue
        pointer = source[1] & 0x1fffffff if 0x80000000 <= source[1] < 0xc0000000 else source[1]
        size = width*(bottom+1)
        if not 128 <= size <= 65536 or pointer+size > len(ram):
            continue
        palettes = list(_PALETTE.finditer(ram, max(0,at-160), at))
        if not palettes:
            continue
        pal = palettes[-1]
        if pal.start() % 8:
            continue
        commands = list(_COMMAND.iter_unpack(pal[0]))
        palptr = commands[0][1]
        if 0x80000000 <= palptr < 0xc0000000:
            palptr &= 0x1fffffff
        count = ((commands[4][1] >> 14) & 1023)+1
        mode = commands[-1][1]
        if (count != 16 or commands[2][1] >> 24 != commands[4][1] >> 24
                or mode not in (0x8000, 0xc000) or palptr+32 > len(ram)
                or any(ram[i] in (0xf0,0xba) for i in range(pal.end(),at,8))):
            continue
        pixels, palette = bytes(ram[pointer:pointer+size]), bytes(ram[palptr:palptr+32])
        if len(set(pixels)) < 8 or len(set(palette)) < 4:
            continue
        observations.append(dict(pixels=pixels, palette=palette, source_width=width, left=left, top=top,
                                 width=tw, height=th, palette_format='ia16' if mode == 0xc000 else 'rgba5551-be'))
        if len(observations) >= MAX_OBSERVATIONS:
            break
    return observations


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    """Require complete observed source rows and palette in bounded resources."""
    observations = []
    for ram in snapshots:
        observations.extend(_captured(ram, check)[:MAX_OBSERVATIONS-len(observations)])
        if len(observations) >= MAX_OBSERVATIONS:
            break
    if not observations:
        return []
    matches = [[] for _ in observations]
    budget, candidates = [MAX_EXPANDED], 0
    for at in range(0, len(image)-8, 4):
        if not at % 0x40000:
            check()
            progress(dict(phase='Checking captured packed tiles',done=at,total=len(image)))
        size = int.from_bytes(image[at:at+4], 'big')
        end = at+size
        if not 64 <= size <= 0x20000 or size % 4 or end > len(image):
            continue
        tail = image[max(at+4,end-16):end].rstrip(b'\0')
        if not tail or tail[-1] != 5:
            continue
        candidates += 1
        if candidates > MAX_CANDIDATES:
            break
        data = unpack(image[at:end], budget=budget)
        if not budget[0]:
            break
        if data is None:
            continue
        for index, item in enumerate(observations):
            pixels, palette = item['pixels'], item['palette']
            offset = data.find(pixels)
            pal = data.find(palette)
            if offset >= 0 and pal >= 0 and data.find(pixels,offset+1) < 0 and data.find(palette,pal+1) < 0:
                matches[index].append((at,size,offset,pal))
    found = {}
    for item, candidates in zip(observations, matches):
        if not 1 <= len(candidates) <= 8:
            continue
        for at, size, offset, palette in candidates:
            detail = {k:v for k,v in item.items() if k not in ('pixels','palette')}
            detail.update(pixel_offset=offset, palette_offset=palette)
            key = (at, offset, palette, item['left'], item['top'], item['width'], item['height'])
            reason = 'The captured tile load and palette match this decoded bounded resource.'
            if len(candidates) > 1:
                reason += ' Other resources contain the same observed pixels and palette; the loaded copy is unknown.'
            found[key] = dict(offset=at,size=size,kind='image',media='image',layout=LAYOUT,confidence='validated',
                              label=f"CI4 {item['width']}×{item['height']} · captured packed tile",**detail,
                              preview_settings=dict(source='rom',format='auto',offset=at),reason=reason)
    return list(found.values())


def preview(image, asset, selection):
    at, size = asset['offset'], asset['size']
    data = unpack(image[at:at+size]) if 0 <= at <= len(image)-size else None
    if data is None:
        raise formats.AssetError('The packed resource changed. Scan ROM Explorer again.')
    stride, left, top = asset['source_width'], asset['left'], asset['top']
    width, height, offset = asset['width'], asset['height'], asset['pixel_offset']
    pal = asset['palette_offset']
    row = width//2
    if (width % 2 or min(stride,left,top,width,height,offset,pal) < 0 or left+row > stride
            or offset+(top+height-1)*stride+left+row > len(data) or pal+32 > len(data)):
        raise formats.AssetError('The captured tile is outside the packed resource. Scan ROM Explorer again.')
    pixels = b''.join(data[offset+(top+y)*stride+left:offset+(top+y)*stride+left+row] for y in range(height))
    result = formats.preview(pixels+data[pal:pal+32],dict(format='ci4',width=width,height=height,offset=0,
                                                           palette_offset=len(pixels),palette_format=asset['palette_format']))
    result['details']['note'] = asset['reason']
    result['settings'] = asset['preview_settings']
    return result
