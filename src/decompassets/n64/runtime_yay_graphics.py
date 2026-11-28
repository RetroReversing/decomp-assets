"""Find textures in a Yay0 resource whose segment placement was observed in RAM."""

import re
import struct
from itertools import pairwise

from .. import formats
from . import display_lists, mwo_graphics

LAYOUT = 'runtime-yay0-textures'
MAX_EXPANDED = 128 * 1024 * 1024
_SEGMENT = re.compile(rb'\xdb\x06\x00[\x04\x08\x0c\x10\x14\x18\x1c\x20\x24\x28\x2c\x30\x34\x38\x3c]')


def unpack(image):
    """Decode one bounded Yay0 block and retain its exact used extent."""
    if image[:4] != b'Yay0':
        return None
    try:
        data, codec, used = formats.unpack_extent(image)
    except formats.AssetError:
        return None
    return (data, used) if codec == 'Yay0' else None


def _assignments(ram):
    found = set()
    for match in _SEGMENT.finditer(ram):
        at = match.start()
        if at % 8 or at+8 > len(ram):
            continue
        segment = ram[at+3]//4
        base = int.from_bytes(ram[at+4:at+8], 'big')
        if 0x80000000 <= base < 0xc0000000:
            base &= 0x1fffffff
        elif base >= len(ram):
            continue
        if base < len(ram):
            found.add((segment,base))
    return found


def _graphics(data, ram, assignments):
    """Require a unique complete loaded resource and its segment assignment."""
    if len(data) < 128 or len(data) > len(ram):
        return [], []
    prefix = next((data[x:x+64] for x in (0,64,128,256,512)
                   if x+64 <= len(data) and len(set(data[x:x+64])) >= 8
                   and data.find(data[x:x+64]) == x and data.find(data[x:x+64],x+1) < 0), None)
    if prefix is None:
        return [], []
    shift = data.find(prefix)
    at = ram.find(prefix)
    if at < 0 or ram.find(prefix,at+1) >= 0:
        return [], []
    base = at-shift
    if base < 0 or ram[base:base+len(data)] != data:
        return [], []
    segments = {segment for segment,address in assignments if address == base}
    if not segments:
        return [], []
    # Resolve only this resource's own segmented texture pointers. The
    # captured segment assignment and complete payload independently agree.
    commands = bytearray(data)
    for pos in range(0,len(commands)-7,8):
        word, address = struct.unpack_from('>II',commands,pos)
        if ((word >> 24 == 0xfd or display_lists._vertex_count(word))
                and address >> 24 in segments and address & 0xffffff < len(data)):
            struct.pack_into('>I',commands,pos+4,0x80000000 | (address & 0xffffff))
    textures = list(mwo_graphics.texture_items(commands,dict(start=0,end=len(commands)),data,0))
    vertices, loads = display_lists._commands(data,lambda: None)
    meshes, seen = [], set()
    for group in display_lists._files(vertices,loads):
        if not any(space in segments for _,space,_,_ in group['vertices']):
            continue
        end = min(group['end']+96,len(data)) & ~7
        for start,stop in pairwise([*display_lists._starts(data,group),end]):
            parsed = mwo_graphics._geometry(commands,data,0,start,stop)
            raw = bytes(commands[start:stop])
            if not parsed or raw in seen:
                continue
            seen.add(raw)
            _, _, (_, points, faces) = parsed
            meshes.append(dict(name=f'Mesh {len(meshes)+1}',commands=raw.hex(),base=0,
                               vertices=len(points),triangles=len(faces)))
            if len(meshes) >= 256:
                return textures, meshes
    return textures, meshes


def regions(image, snapshots, *, check=lambda: None, progress=lambda _: None):
    snapshots = [(ram,_assignments(ram)) for ram in snapshots]
    if not any(assignments for _,assignments in snapshots):
        return []
    found = []
    expanded = 0
    candidates = [m.start() for m in re.finditer(b'Yay0',image) if m.start() % 8 == 0]
    for number, start in enumerate(candidates):
        if number % 16 == 0:
            check()
            progress(dict(phase='Checking runtime Yay0 textures',done=number,total=len(candidates)))
        parsed = unpack(image[start:start+formats.MAX_BYTES])
        if not parsed:
            continue
        data, used = parsed
        expanded += len(data)
        if expanded > MAX_EXPANDED:
            break
        items, meshes = {}, {}
        for ram,assignments in snapshots:
            textures, models = _graphics(data,ram,assignments)
            for item in textures:
                items.setdefault(tuple(item['preview_settings'].items()),item)
            for model in models:
                meshes.setdefault(model['commands'],model)
        if items:
            textures = list(items.values())
            first = textures[0]
            found.append(dict(offset=start,size=used,expanded_size=len(data),kind='image',layout=LAYOUT,
                              codec='yay0',label='Yay0 textures in a loaded segment',confidence='validated',
                              textures=textures,frames=1,palettes=first['palettes'],levels=first['levels'],
                              preview_settings=dict(first['preview_settings'] | {'source':'rom','offset':start}),
                              reason='The complete decoded resource and its segment assignment match captured RAM; '
                                     'embedded display commands describe these textures.'))
        if meshes:
            from . import runtime_packed_graphics

            models = list(meshes.values())
            found.append(dict(offset=start,size=used,kind='3d model',media='model',
                              layout=runtime_packed_graphics.MODEL,codec='yay0',
                              label='Yay0 models in a loaded segment',confidence='validated',meshes=models,
                              vertices=sum(m['vertices'] for m in models),triangles=sum(m['triangles'] for m in models),
                              preview_settings=dict(source='rom',format='auto',offset=start),
                              reason='The complete decoded resource and its segment assignment match captured RAM; '
                                     'embedded display commands describe these local meshes.'))
    return found
