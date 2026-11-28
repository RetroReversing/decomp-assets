"""CI4 textures backed by captured tasks and bounded LSB-first LZ streams."""
import hashlib
import struct

from .. import formats
from .runtime_variable_lz import _observed

LAYOUT = 'runtime-lsb-lz-ci4'
_MAX_OUTPUT = 65568
_MAX_CANDIDATES = 8192
_MAX_TOTAL = 64*1024*1024


def decode(source, *, max_output=_MAX_OUTPUT):
    """Decode the seeded literal and overlapping-copy bitstream."""
    if len(source) < 8:
        return None
    size, distance_bits, length_bits = struct.unpack_from('>IHH',source)
    if not 1 <= distance_bits <= 12 or not 1 <= length_bits <= 12 or distance_bits+length_bits > 16:
        return None
    seed = (1 << distance_bits)+1
    if not seed <= size <= max_output or len(source) < 8+seed:
        return None
    output = bytearray(source[8:8+seed])
    bit = (8+seed)*8

    def read(count):
        nonlocal bit
        if bit+count > len(source)*8:
            raise ValueError
        value = (int.from_bytes(source[bit//8:bit//8+3],'little') >> (bit%8)) & ((1 << count)-1)
        bit += count
        return value

    try:
        while len(output) < size:
            if read(1):
                code = read(distance_bits+length_bits)
                distance = (code >> length_bits)+1
                length = (code & ((1 << length_bits)-1))+1
                if distance > len(output) or len(output)+length > size:
                    return None
                for _ in range(length):
                    output.append(output[-distance])
            else:
                output.append(read(8))
    except ValueError:
        return None
    return bytes(output),(bit+7)//8


def has_resources(image, check=lambda: None):
    """Request frame captures only after four bounded streams validate."""
    marker = b'\x00\x04\x00\x03'
    pos = valid = tries = total = 0
    while tries < _MAX_CANDIDATES and (at := image.find(marker,pos)) >= 0:
        pos = at+4
        if at < 4:
            continue
        tries += 1
        if not tries%128:
            check()
        start = at-4
        size = int.from_bytes(image[start:at],'big')
        if not 32 <= size <= _MAX_OUTPUT:
            continue
        total += size
        if total > _MAX_TOTAL:
            return False
        if decode(image[start:start+min(len(image)-start,2*size+128)]):
            valid += 1
            if valid >= 4:
                return True
    return False


def regions(image, frames, *, check=lambda: None):
    """Require a complete decoded palette and pixels to match a submitted task."""
    wanted = {}
    for ram, task in frames:
        for pointer,width,height,palette in _observed(ram,task):
            length = width*height//2
            if pointer < 32 or pointer+length > len(ram) or ram[pointer-32:pointer] != palette:
                continue
            raw = bytes(ram[pointer-32:pointer+length])
            if len(set(raw[32:])) >= 4:
                wanted.setdefault(len(raw),{}).setdefault(raw,set()).add((width,height))
    if not wanted:
        return []
    found = []
    total = candidates = 0
    for size, targets in wanted.items():
        pos = 0
        marker = size.to_bytes(4,'big')
        while (start := image.find(marker,pos)) >= 0 and candidates < _MAX_CANDIDATES:
            pos = start+1
            candidates += 1
            if not candidates%128:
                check()
            if start+8 > len(image):
                continue
            _, distance_bits, length_bits = struct.unpack_from('>IHH',image,start)
            if not (1 <= distance_bits <= 12 and 1 <= length_bits <= 12 and distance_bits+length_bits <= 16):
                continue
            total += size
            if total > _MAX_TOTAL:
                return []
            source = image[start:start+min(len(image)-start,2*size+128)]
            result = decode(source)
            if not result:
                continue
            raw, used = result
            if raw not in targets:
                continue
            for width,height in targets[raw]:
                found.append(dict(offset=start,size=used,kind='image',media='image',layout=LAYOUT,
                                  confidence='validated',label=f'{width}×{height} CI4 · captured palette',
                                  width=width,height=height,frames=1,palettes=1,decoded_size=size,
                                  digest=hashlib.sha256(raw).hexdigest(),
                                  preview_settings=dict(source='rom',format='auto',offset=start,
                                                        width=width,height=height),
                                  reason='A submitted graphics task supplies dimensions and palette; '
                                         'the complete decoded palette and pixels match its captured memory.'))
    return found


def preview(image, asset, selection):
    source = image[asset['offset']:asset['offset']+asset['size']]
    result = decode(source)
    if not result or hashlib.sha256(result[0]).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed texture changed. Scan ROM Explorer again.')
    raw = result[0]
    width,height = asset['width'],asset['height']
    if len(raw) != 32+width*height//2:
        raise formats.AssetError('The compressed texture bounds changed. Scan ROM Explorer again.')
    rendered = formats.preview(raw,dict(format='ci4',width=width,height=height,offset=32,palette_offset=0))
    rendered['details']['note'] = asset['reason']
    rendered['settings'] = dict(source='rom',format='auto',offset=asset['offset'])
    return rendered
