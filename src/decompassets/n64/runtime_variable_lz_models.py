"""Task-reached geometry whose vertices are uniquely backed by LZ resources."""
import hashlib
import struct

from .. import formats
from . import display_lists, display_meshes, mwo_graphics, runtime_variable_lz

LAYOUT = 'runtime-variable-lz-model'
has_resources = runtime_variable_lz.has_resources


def regions(image, frames, *, check=lambda: None):
    streams = []
    total = 0
    for base, rows in runtime_variable_lz.directories(image, check):
        for row, next_row in zip(rows, rows[1:]):
            kind, size, relative, _ = row
            start, end = base+relative, base+next_row[2]
            if kind & 0x8000000 or end-start > runtime_variable_lz._LIMIT:
                continue
            result = runtime_variable_lz.decode(image[start:end], size)
            if not result or end-start-result[1] > 1:
                continue
            total += size
            if total > runtime_variable_lz._MAX_TOTAL:
                return []
            streams.append((start, end-start, result[0]))
    found = {}
    for ram, task in frames:
        if len(task) != 64:
            continue
        words = struct.unpack('>16I', task)
        pc = words[12] & 0x1fffffff
        if words[0] != 1 or pc % 8 or not 0 <= pc <= len(ram)-8:
            continue
        segments, stack, visited = {0: 0}, [], set()
        def resolve(pointer, segments=segments):
            space = pointer >> 24
            if space in (0x80, 0xa0):
                return pointer & 0x1fffffff
            return segments[space]+(pointer & 0xffffff) if space in segments else -1
        for step in range(65536):
            if not step % 1024:
                check()
            if pc in visited or pc % 8 or not 0 <= pc <= len(ram)-8:
                break
            visited.add(pc)
            word, pointer = struct.unpack_from('>II', ram, pc)
            op = word >> 24
            if word & 0xffff0000 == 0xdb060000 and not (word & 0xffff) % 4:
                slot = (word & 0xffff)//4
                if slot < 16 and pointer >> 24 in (0, 0x80, 0xa0):
                    segments[slot] = pointer & 0x1fffffff
            elif op == 0xde:
                target = resolve(pointer)
                if target % 8 or not 0 <= target <= len(ram)-8 or len(stack) >= 32:
                    break
                if not word >> 16 & 0xff:
                    stack.append(pc+8)
                pc = target
                continue
            elif op == 0xdf:
                if not stack:
                    break
                pc = stack.pop()
                continue
            elif op == 1 and (count := display_lists._vertex_count(word)) >= 4:
                address = resolve(pointer)
                if 0 <= address <= len(ram)-16*count:
                    first = bytes(ram[address:address+16*count])
                    matches = []
                    if len(set(first)) >= 8:
                        for start, size, raw in streams:
                            pos = raw.find(first)
                            if pos >= 0:
                                matches.append((start, size, raw, pos))
                                if raw.find(first, pos+1) >= 0:
                                    matches.append((start, size, raw, pos+1))
                    if len(matches) == 1:
                        start, size, raw, pos = matches[0]
                        delta = pos-address
                        parsed = display_meshes.geometry(ram, pc, min(len(ram), pc+0x8000), segments)
                        if parsed:
                            end, points, faces = parsed
                            if len(faces) >= 3 and all(len({p[axis] for p in points}) >= 2 for axis in range(3)):
                                commands = bytearray(ram[pc:end]); spans = []
                                for at in range(0, len(commands), 8):
                                    w, p = struct.unpack_from('>II', commands, at)
                                    n = display_lists._vertex_count(w)
                                    if not n:
                                        continue
                                    physical = resolve(p); offset = physical+delta
                                    if (physical < 0 or physical+16*n > len(ram) or offset < 0
                                            or offset+16*n > len(raw)
                                            or ram[physical:physical+16*n] != raw[offset:offset+16*n]):
                                        break
                                    spans.append((offset, offset+16*n))
                                    struct.pack_into('>I', commands, at+4, 0x80000000 | physical)
                                else:
                                    if spans:
                                        lo = min(a for a, _ in spans); hi = max(b for _, b in spans)
                                        address_base = lo-delta
                                        if mwo_graphics._geometry(commands, raw[lo:hi], address_base, 0, len(commands)):
                                            key = start, lo, hi, bytes(commands)
                                            found[key] = dict(offset=start, size=size, kind='3d model', media='model',
                                                layout=LAYOUT, label='Runtime-backed compressed mesh', confidence='validated',
                                                vertices=len(points), triangles=len(faces), decoded_size=len(raw),
                                                digest=hashlib.sha256(raw).hexdigest(), lo=lo, hi=hi, base=address_base,
                                                commands=commands.hex(), preview_settings=dict(source='rom', format='auto', offset=start),
                                                reason='A submitted graphics task reaches this mesh; every loaded vertex matches one unique decompressed resource mapping.')
                                            if len(found) >= 128:
                                                return _group(found.values())
                                            pc = end
                                            continue
            pc += 8
    return _group(found.values())


def _group(items):
    groups = {}
    for item in items:
        key = item['offset'], item['size'], item['digest']
        group = groups.setdefault(key, dict(item, meshes=[], vertices=0, triangles=0))
        mesh = {k: item[k] for k in ('lo', 'hi', 'base', 'commands', 'vertices', 'triangles')}
        mesh['name'] = f"Mesh {len(group['meshes'])+1}"
        group['meshes'].append(mesh)
        group['vertices'] += mesh['vertices']
        group['triangles'] += mesh['triangles']
    return list(groups.values())


def preview(image, asset, selection):
    result = runtime_variable_lz.decode(image[asset['offset']:asset['offset']+asset['size']], asset['decoded_size'])
    if not result or hashlib.sha256(result[0]).hexdigest() != asset.get('digest'):
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    try:
        index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
        mesh = asset['meshes'][index]
        commands = bytes.fromhex(mesh['commands'])
        lo, hi, base = mesh['lo'], mesh['hi'], mesh['base']
        if not 0 <= lo < hi <= len(result[0]):
            raise ValueError
        parsed = mwo_graphics._geometry(commands, result[0][lo:hi], base, 0, len(commands))
    except (KeyError, TypeError, ValueError):
        parsed = None
    if not parsed:
        raise formats.AssetError('The captured model commands are invalid. Scan ROM Explorer again.')
    combined, offset, _ = parsed
    return display_meshes.preview(combined, dict(offset=offset, size=len(commands), label=asset['label'],
        address_maps=[(128, -base)], preview_settings=asset['preview_settings']), {})
