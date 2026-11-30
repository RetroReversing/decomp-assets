"""Bounded indexed materials and per-corner UVs for local chunked scene meshes."""
import struct

from .. import formats, rnc
from . import chunked_scene_models as scene
from . import display_lists

_MAX_MATERIALS = 128
_MAX_TEXTURE_BYTES = 16 * 1024 * 1024
_MATERIAL_STATE = frozenset((0xb6,0xb7,0xb9,0xba,0xbb,0xbc,0xe6,0xe7,0xe8,
                             0xf0,0xf2,0xf3,0xf4,0xf5,0xfa,0xfb,0xfc,0xfd))


class _Reader:
    """Read each independently compressed chunk at most once per preview."""
    def __init__(self, image, block):
        self.image, self.block, self.cache = image, block, {}

    def read(self, start, end):
        if not 0 <= start <= end <= self.block['size']:
            raise ValueError
        if start == end:
            return b''
        step = self.block['chunk_bytes']
        first, last = start//step, (end-1)//step
        for index in range(first, last+1):
            if index not in self.cache:
                lo = index*step
                self.cache[index] = rnc.unpack_chunked(self.image, self.block, lo, min(lo+step, self.block['size']))
        data = b''.join(self.cache[index] for index in range(first, last+1))
        return data[start-first*step:end-first*step]


def _directory(reader, start, end):
    if end-start < 12:
        return None
    count = int.from_bytes(reader.read(start, start+4), 'big')
    if not 1 <= count <= scene._MAX_DIRECTORY:
        return None
    first = (4*(count+2)+7) & ~7
    if start+first > end:
        return None
    header = reader.read(start, start+first)
    offsets = struct.unpack_from(f'>{count+1}I', header, 4)
    if (offsets[0] != first or offsets[-1] != end-start or any(a >= b for a,b in zip(offsets, offsets[1:]))
            or any(header[4*(count+2):first])):
        return None
    return [(start+a,start+b) for a,b in zip(offsets,offsets[1:])]


def _wrap(mode, mask, extent):
    if mode & 2 or not mask:
        return 'clamp'
    if 1 << mask != extent:
        return None
    return 'mirror' if mode & 1 else 'repeat'


def _solid(member, lo, hi, ra, rb):
    """Primitive colour, optionally multiplied by shade, without texture relocations."""
    if rb-ra != 8 or any(member[ra:rb]):
        return None
    prim = combine = texture = None
    for at in range(lo,hi-8,8):
        word, value = struct.unpack_from('>II',member,at)
        op = word >> 24
        if op not in _MATERIAL_STATE or op == 0xfd:
            return None
        if op == 0xfa:
            prim = value.to_bytes(4,'big')
        elif op == 0xfc:
            combine = word,value
        elif op == 0xbb:
            texture = word,value
    if (prim is None or combine not in ((0xfc327e64,0xfffff7fb), (0xfcffffff,0xfffdf6fb))
            or texture != (0xbb000000,0)):
        return None
    return dict(color=list(prim))


def _material(member, span, texture_files, reader):
    children = scene._directory(member, *span)
    if not children or len(children) != 2:
        return None
    (lo,hi),(ra,rb) = children
    if (hi-lo < 16 or (hi-lo)%8 or hi-lo > 32768 or member[hi-8:hi] != bytes.fromhex('b800000000000000')
            or rb-ra < 8):
        return None
    solid = _solid(member,lo,hi,ra,rb)
    if solid:
        return solid
    stride, count = struct.unpack_from('>II', member, ra)
    if (stride != 12 or count != 2 or not 8+12*count <= rb-ra <= 15+12*count
            or any(member[ra+8+12*count:rb])):
        return None
    reloc = [struct.unpack_from('>3I', member, ra+8+12*i) for i in range(count)]
    if {kind for _,kind,_ in reloc} != {0,1}:
        return None
    pointers = set()
    for offset, kind, index in reloc:
        expected = b'\xfd\x50\0\0' if kind == 0 else b'\xfd\x10\0\0'
        if (offset % 8 != 4 or offset+4 > hi-lo or offset in pointers or index >= len(texture_files)
                or member[lo+offset-4:lo+offset] != expected or any(member[lo+offset:lo+offset+4])):
            return None
        pointers.add(offset)
    if {at+4 for at in range(0,hi-lo,8) if member[lo+at] == 0xfd} != pointers:
        return None
    # No draws, calls or earlier end markers may alter the state represented by
    # this material. The synthetic draw asks the shared RDP parser for its tile.
    for at in range(lo, hi-8, 8):
        op = member[at]
        if op not in _MATERIAL_STATE:
            return None
    commands = bytearray(member[lo:hi-8]+bytes.fromhex('bf00000000000204b800000000000000')+bytes(8))
    indices = {}
    for offset, kind, index in reloc:
        struct.pack_into('>I', commands, offset, 0x80001000 if kind == 0 else 0x80003000)
        indices[kind] = index
    tiles = list(display_lists._textures(commands, dict(start=0, end=len(commands)-16), draws_only=True))
    if len(tiles) != 1:
        return None
    tile = tiles[0]
    width, height = tile['width'], tile['height']
    fmt = tile['fmt']
    entries = 16 if fmt == 'ci4' else 256 if fmt == 'ci8' else 0
    bits = 4 if fmt == 'ci4' else 8
    if (not entries or tile['address'] != 0x1000 or tile.get('palette_address') != 0x3000
            or tile.get('palette_entries') != entries or tile.get('palette_space') != 128 or tile.get('swapped')
            or tile['shift_s'] or tile['shift_t'] or width & (width-1) or height & (height-1)
            or not 1 <= width <= 1024 or not 1 <= height <= 1024
            or tile['bytes'] != ((width*bits+7)//8)*height):
        return None
    s, t = _wrap(tile['wrap_s'], tile['mask_s'], width), _wrap(tile['wrap_t'], tile['mask_t'], height)
    if s is None or s != t:
        return None  # The viewer currently has one wrap mode for both axes.
    records = []
    for kind, part in ((0,0), (1,1)):
        start,end = texture_files[indices[kind]]
        if not 0 < end-start <= 1024*1024:
            return None
        record = reader.read(start,end)
        members = scene._directory(record, 0, len(record))
        if not members or len(members) != 2:
            return None
        a,b = members[part]
        size = tile['bytes'] if kind == 0 else entries*2
        if b-a != size+8 or struct.unpack_from('>II',record,a) != (size,1):
            return None
        records.append(record[a+8:b])
    image = formats.preview(records[0]+records[1], dict(format=fmt, width=width, height=height, offset=0,
        palette_offset=len(records[0]), palette_format=tile['palette_format']))['data_url']
    return dict(format=fmt, width=width, height=height, scale=tile['scale'], wrap=s, image=image)


def _faces(member, command, relocations, vertices):
    """Interpret vertex loads and ST modifications with state per cache slot."""
    if not scene._mesh(member, command, relocations, vertices):
        return None
    lo,hi = command
    ra,_ = relocations
    count = int.from_bytes(member[ra+4:ra+8], 'big')
    reloc = {offset:index for offset,kind,index in (struct.unpack_from('>3I',member,ra+8+12*i)
                                                    for i in range(count)) if kind == 2}
    cache, faces = {}, []
    for at in range(0,hi-lo,8):
        word, value = struct.unpack_from('>II',member,lo+at)
        op = word >> 24
        if op == 4:
            n, first = display_lists._vertex_count(word), (word >> 17) & 127
            if not n or first+n > 32 or at+4 not in reloc or (word & 1023)+1 != 16*n:
                return None
            base = reloc[at+4]
            if 16*(base+n) > len(vertices):
                return None
            for i in range(n):
                index = base+i
                cache[first+i] = index,struct.unpack_from('>2h',vertices,16*index+8)
        elif op == 0xb2:
            slot = word & 0xffff
            if (word >> 16) & 255 != 0x14 or slot%2 or slot//2 not in cache:
                return None
            index,_ = cache[slot//2]
            cache[slot//2] = index,struct.unpack('>2h',value.to_bytes(4,'big'))
        elif op in (0xb1,0xbf):
            for triangle in ((word,value) if op == 0xb1 else (value,)):
                slots = [(triangle >> shift) & 255 for shift in (16,8,0)]
                if any(slot%2 or slot//2 not in cache for slot in slots):
                    return None
                faces.append(tuple(cache[slot//2] for slot in slots))
        elif op == 0xb8:
            break
    return faces


def preview(image, block, member, neutral):
    """Link proven materials; return None if the local geometry cannot be reproduced."""
    try:
        if neutral['partial']:
            return None
        reader = _Reader(image,block)
        root = _directory(reader,0,block['size'])
        if not root or len(root) != 2:
            return None
        texture_files = _directory(reader,*root[1])
        parts = scene._directory(member,0,len(member))
        if not texture_files or not parts or len(parts)!=5:
            return None
        material_files = scene._directory(member,*parts[2])
        if not material_files or len(material_files)>_MAX_MATERIALS:
            return None
        va,vb = parts[4]
        vertices = member[va+8:vb]
        positions = [struct.unpack_from('>3h',vertices,i) for i in range(0,len(vertices),16)]
        material_cache, materials, surfaces = {}, [], []
        stack = [(*parts[3],None,0)]
        visits = budget = pixels = recognized = 0
        unsupported = False
        while stack:
            lo,hi,material,depth = stack.pop()
            visits += 1
            if visits > scene._MAX_LISTS or depth > scene._MAX_DEPTH:
                return None
            children = scene._directory(member,lo,hi)
            if not children:
                continue
            if len(children)==2:
                (a,b),(c,d) = children
                if b-a==8 and member[a+4:b]==bytes(4):
                    index = int.from_bytes(member[a:a+4],'big')
                    if index < len(material_files):
                        stack.append((c,d,index,depth+1))
                        continue
                faces = _faces(member,children[0],children[1],vertices)
                if faces is not None:
                    if material not in material_cache:
                        try:
                            parsed = (_material(member,material_files[material],texture_files,reader)
                                      if material is not None else None)
                        except (IndexError, KeyError, TypeError, ValueError, struct.error, rnc.RncError, formats.AssetError):
                            parsed = None
                        if parsed:
                            recognized += 1
                            if 'image' in parsed:
                                budget += len(parsed['image'])
                                pixels += parsed['width']*parsed['height']*4
                                if budget > _MAX_TEXTURE_BYTES or pixels > _MAX_TEXTURE_BYTES:
                                    return None
                                parsed['slot'] = len(materials)
                                materials.append(dict(name=f"{parsed['format'].upper()} {parsed['width']}×{parsed['height']}",
                                                      state='linked',image=parsed['image'],wrap=parsed['wrap']))
                        else:
                            unsupported = True
                        material_cache[material] = parsed
                    parsed = material_cache[material]
                    for face in faces:
                        ids = [corner[0] for corner in face]
                        uv = [[0,0] for _ in face]
                        if parsed and 'image' in parsed:
                            w,h = parsed['width'],parsed['height']
                            ss,ts = (65536 if x==65535 else x for x in parsed['scale'])
                            uv = [[st[0]*ss/(65536*32*w),st[1]*ts/(65536*32*h)] for _,st in face]
                        color = parsed.get('color', [255,255,255,255]) if parsed else [255,255,255,255]
                        surfaces.append(dict(indices=ids,uv=uv,colors=[color]*3,
                                             material=parsed.get('slot') if parsed else None))
                    continue
            stack.extend((a,b,material,depth+1) for a,b in reversed(children))
        if not recognized or len(surfaces)!=len(neutral['faces']):
            return None
        expected = [tuple(neutral['vertices'][i] for i in face) for face in neutral['faces']]
        actual = [tuple(positions[i] for i in surface['indices']) for surface in surfaces]
        if actual != expected:
            return None
        for surface, face in zip(surfaces,neutral['faces']):
            surface['indices'] = face
        return dict(vertices=neutral['vertices'],surfaces=surfaces,materials=materials,partial=unsupported)
    except (IndexError, KeyError, TypeError, ValueError, struct.error, rnc.RncError, formats.AssetError):
        return None
