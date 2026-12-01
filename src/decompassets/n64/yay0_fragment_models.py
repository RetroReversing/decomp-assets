"""Local meshes in indexed Yay0-compressed executable fragments.

A fragment's loader materializes its root through a MIPS LUI/addiu pair. The
linked megabyte-aligned address and stored display-list pointers establish the
mapping for F3DEX2 vertex loads. See the public loader implementation:
https://github.com/Deftones565/gen1recomp-mod-stadium2-importer/blob/main/lib/extract.lua
"""
import struct

from .. import formats
from . import display_lists, display_meshes

LAYOUT = 'yay0-fragment-model'
MAX_FRAGMENT = 4 * 1024 * 1024
MAX_TOTAL = 128 * 1024 * 1024


def _archive(image, at):
    if at % 16 or at+16 > len(image):
        return None
    tag, zero, size, count = struct.unpack_from('>4I', image, at)
    if tag != 0xef or zero or not 3 <= count <= 4095 or size % 16 or at+size > len(image):
        return None
    header = 16+16*count
    if header > size:
        return None
    members, last = [], header
    for i in range(count):
        offset, length, zero1, zero2 = struct.unpack_from('>4I', image, at+16+16*i)
        if zero1 or zero2:
            return None
        if not length:
            continue
        if offset < last or offset % 16 or length % 16 or offset+length > size:
            return None
        members.append((at+offset, at+offset+length))
        last = offset+length
    if sum(image[a:a+8] == b'PERS-SZP' for a, _ in members) < 3:
        return None
    return size, members


def _unpack(image, start, end):
    if start < 0 or start+40 > end or end > len(image) or image[start:start+8] != b'PERS-SZP':
        return None
    offset, size, duplicate, zero = struct.unpack_from('>4I', image, start+8)
    if (offset < 24 or offset+16 > end-start or size != duplicate or zero
            or not 0 < size <= MAX_FRAGMENT or image[start+offset:start+offset+4] != b'Yay0'
            or int.from_bytes(image[start+offset+4:start+offset+8], 'big') != size):
        return None
    try:
        raw, _ = formats.unpack(image[start+offset:end])
    except formats.AssetError:
        return None
    return raw if len(raw) == size else None


def _base(data):
    if len(data) < 0x80 or data[8:16] != b'FRAGMENT':
        return None
    for at in range(0x20, 0x7c, 4):
        first, second = struct.unpack_from('>II', data, at)
        reg = (first >> 16) & 31
        if (first >> 26 != 15 or second >> 26 != 9 or (second >> 21) & 31 != reg
                or (second >> 16) & 31 != reg):
            continue
        low = second & 0xffff
        root = (((first & 0xffff) << 16) + (low-0x10000 if low & 0x8000 else low)) & 0xffffffff
        base = root & 0xfff00000
        if 0x80000000 <= base < 0xa0000000 and root-base+20 <= len(data):
            return base
    return None


def _meshes(data):
    base = _base(data)
    if base is None:
        return []
    translated = bytearray(data)
    pointers = set(struct.unpack_from('>I', data, at)[0] for at in range(0, len(data)-3, 4))
    starts = []
    for at in range(0, len(data)-7, 8):
        word, address = struct.unpack_from('>II', data, at)
        if (display_lists._vertex_count(word) and address >> 24 == base >> 24
                and base <= address < base+len(data)):
            translated[at+4] = 0x80
            if base+at in pointers:
                starts.append(at)
    parts, last = [], -1
    for at in starts:
        if at < last:
            continue
        parsed = display_meshes.geometry(translated, at, len(data), {128: -(base & 0xffffff)})
        if parsed:
            last, vertices, faces = parsed
            parts.append((at, last, vertices, faces))
            if len(parts) >= 256:
                break
    return parts


def regions(image, *, check=lambda: None, progress=lambda _: None, **kwargs):
    result, cursor, expanded = [], 0, 0
    marker = b'\x00\x00\x00\xef\x00\x00\x00\x00'
    while (at := image.find(marker, cursor)) >= 0:
        cursor = at+8
        check()
        archive = _archive(image, at)
        if not archive:
            continue
        size, members = archive
        for i, (start, end) in enumerate(members):
            if i % 16 == 0:
                check()
                progress(dict(phase='Checking compressed model fragments', done=i, total=len(members)))
            raw = _unpack(image, start, end)
            if raw is None:
                continue
            expanded += len(raw)
            if expanded > MAX_TOTAL:
                return result
            parts = _meshes(raw)
            if not parts:
                continue
            result.append(dict(offset=start, size=end-start, kind='3d model', media='model', layout=LAYOUT,
                confidence='validated', label=f'Compressed fragment · {len(parts)} local meshes',
                vertices=sum(len(v) for _, _, v, _ in parts), triangles=sum(len(f) for _, _, _, f in parts),
                meshes=[dict(name=f'Mesh {j+1}', vertices=len(v), triangles=len(f))
                        for j, (_, _, v, f) in enumerate(parts)],
                reason='The archive, fragment pointers and complete display lists bound the local geometry.',
                preview_settings=dict(source='rom', format='auto', offset=start)))
        cursor = at+size
    return result


def preview(image, asset, selection):
    start, end = asset['offset'], asset['offset']+asset['size']
    raw = _unpack(image, start, end)
    parts = _meshes(raw) if raw else []
    if not parts:
        raise formats.AssetError('The compressed model changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(parts)-1)
    _, _, vertices, faces = parts[index]
    edges = sorted({tuple(sorted((f[i], f[(i+1)%3]))) for f in faces for i in range(3)})
    return dict(media='model', vertices=vertices, triangles=len(faces), edges=edges,
        points=sorted({i for f in faces for i in f}), materials=[],
        surfaces=[dict(indices=f, uv=[[0,0]]*3, colors=[[255,255,255,255]]*3, material=0) for f in faces],
        details=dict(format='Compressed fragment local mesh', vertices=len(vertices), triangles=len(faces)),
        note='Local geometry only; scene transforms, materials and animation are not reconstructed.',
        settings=dict(asset['preview_settings'], mesh=index))
