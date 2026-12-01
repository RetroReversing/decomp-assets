"""Corroborate local LZW model quads against submitted F3DEX tasks."""
import hashlib
import struct
from collections import defaultdict

from . import display_lists, indexed_lzw, indexed_lzw_models, runtime_task_textures

_MAX_QUADS = 100000
_MAX_LINKS = 1000000
_MAX_DECODED = 64 * 1024 * 1024


def _normal(quad):
    base = quad[0]
    return tuple(tuple(point[i] - base[i] for i in range(3)) for point in quad)


def _two_triangles(word, value):
    if word >> 24 != 0xb1:
        return False
    first, second = list(word.to_bytes(4, 'big')[1:]), list(value.to_bytes(4, 'big')[1:])
    if any(index & 1 or index > 6 for index in first + second):
        return False
    first, second = {i // 2 for i in first}, {i // 2 for i in second}
    return len(first) == len(second) == 3 and len(first | second) == 4 and len(first & second) == 2


def _task_quads(ram, task, check):
    if len(task) != 64:
        return set()
    words = struct.unpack('>16I', task)
    ucode, size, start = words[6] & 0x1fffffff, words[7], words[12] & 0x1fffffff
    if words[0] != 1 or not 0 < size <= 0x800 or ucode + size > len(ram):
        return set()
    name = ram[ucode:ucode+size]
    marker = name.find(b'RSP Gfx ucode ')
    if marker < 0:
        return set()
    name = name[marker:marker+128].split(b'\0', 1)[0]
    if not (b'F3DEX' in name or b'F3DLX' in name) or b' 1.' not in name:
        return set()
    trace = runtime_task_textures._trace_f3dex1(ram, start, check, resolve_vertices=True)
    if not trace:
        return set()
    commands = list(struct.iter_unpack('>II', trace))
    quads = set()
    for i, (word, pointer) in enumerate(commands[:-1]):
        if not i % 256:
            check()
        if (word >> 24 != 4 or (word >> 16) & 0xff or display_lists._vertex_count(word) != 4 or pointer >> 24 != 0x80
                or not _two_triangles(*commands[i+1])):
            continue
        address = pointer & 0x1fffffff
        if address + 64 > len(ram):
            continue
        quad = tuple(sorted(struct.unpack_from('>3h', ram, address + 16*j) for j in range(4)))
        if len(set(quad)) == 4:
            quads.add(quad)
    return quads


def corroborate(image, frames, assets, *, check=lambda: None):
    """Return copies annotated only for meshes mostly witnessed at one translation.

    The evidence covers a subset of each mesh; it does not validate materials,
    unobserved geometry, animation, or the other meshes in the same resource.
    """
    observed = set()
    for ram, task in frames:
        observed.update(_task_quads(ram, task, check))
    if not observed:
        return []
    by_shape = defaultdict(list)
    for quad in observed:
        by_shape[_normal(quad)].append(quad)
    out, seen, decoded, processed, links = [], set(), 0, 0, 0
    for asset in assets:
        if asset.get('layout') != indexed_lzw_models.LAYOUT:
            continue
        key = asset.get('offset'), asset.get('size'), asset.get('digest')
        if key in seen:
            continue
        seen.add(key)
        offset, size, digest = key
        if not isinstance(offset, int) or not isinstance(size, int) or offset < 0 or size <= 0 or offset + size > len(image):
            continue
        check()
        result = indexed_lzw.decode(image[offset:offset+size])
        if not result or hashlib.sha256(result[0]).hexdigest() != digest:
            continue
        raw = result[0]
        decoded += len(raw)
        if decoded > _MAX_DECODED:
            break
        meshes = indexed_lzw_models._objects(raw)
        if meshes != asset.get('meshes'):
            continue
        evidence = []
        for mesh_index, mesh in enumerate(meshes):
            quads = set()
            for i in range(mesh['count']):
                processed += 1
                if processed > _MAX_QUADS:
                    return out
                at = mesh['offset'] + 36*i
                quad = tuple(sorted(struct.unpack_from('>3h', raw, at+8*j) for j in range(4)))
                if len(set(quad)) == 4:
                    quads.add(quad)
            if len(quads) < 8:
                continue
            matches = defaultdict(set)
            for quad in quads:
                shape = _normal(quad)
                for seen_quad in by_shape.get(shape, ()):
                    links += 1
                    if links > _MAX_LINKS:
                        return out
                    delta = tuple(seen_quad[0][i]-quad[0][i] for i in range(3))
                    matches[delta].add(quad)
            ranked = sorted(((len(qs), delta, qs) for delta, qs in matches.items()), key=lambda item: item[0], reverse=True)
            if not ranked:
                continue
            count, delta, matched = ranked[0]
            if (count < 8 or count * 5 < len(quads) * 4 or len({_normal(q) for q in matched}) < 4
                    or len(ranked) > 1 and ranked[1][0] == count):
                continue
            evidence.append(dict(mesh=mesh_index, observed_quads=count, source_quads=len(quads), translation=list(delta)))
        if evidence:
            out.append(dict(asset, runtime_evidence=evidence))
    return out
