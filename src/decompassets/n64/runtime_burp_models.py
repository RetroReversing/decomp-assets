"""Task-reached segmented meshes in bounded compressed resource archives."""
import hashlib
import struct
import zlib

from .. import formats
from . import display_lists, display_meshes, runtime_direct_models, runtime_zip_models

LAYOUT = 'runtime-burp-model'
_MAX_RESOURCE = 16 * 1024 * 1024


def archives(image, check=lambda: None):
    """Yield independently bounded, consistently indexed resource members."""
    pos = 0
    while (base := image.find(b'Burp', pos)) >= 0:
        pos = base + 4
        check()
        if base % 4 or base + 8 > len(image):
            continue
        count = int.from_bytes(image[base+4:base+8], 'big')
        if not 2 <= count <= 4096 or base+8+20*count > len(image):
            continue
        entries = []
        for i in range(count):
            size, packed, reserved, offset, flags = struct.unpack_from('>5I', image, base+8+20*i)
            if (reserved or (not size != (not packed)) or (not size and flags) or size > _MAX_RESOURCE or packed > _MAX_RESOURCE
                    or offset < 8+20*count or offset % 4 or base+offset+packed > len(image)
                    or flags not in (0, 0x04000000)):
                break
            if entries and offset < entries[-1][0]+entries[-1][1]:
                break
            entries.append((offset, packed, size, flags))
        else:
            yield base, entries


def unpack(image, start, packed, expected):
    try:
        decoder = zlib.decompressobj(-15)
        data = decoder.decompress(image[start:start+packed], expected+1)
    except zlib.error:
        return None
    if not decoder.eof or decoder.unused_data or len(data) != expected:
        return None
    return data


def observations(snapshots, check=lambda: None):
    """Follow F3DEX calls and segment updates in captured graphics tasks."""
    result = []
    for ram in snapshots:
        for root in list(runtime_direct_models._tasks(ram))[:32]:
            segments, stack, visited, pc = {}, [], set(), root
            def resolve(pointer, segments=segments):
                slot = pointer >> 24
                if slot in (0x80, 0xa0):
                    return pointer & 0x1fffffff
                return segments.get(slot, -0x1000000)+(pointer & 0xffffff)
            for step in range(65536):
                if not step % 1024:
                    check()
                if (pc, tuple(stack), tuple(sorted(segments.items()))) in visited or pc % 8 or not 0 <= pc <= len(ram)-8:
                    break
                visited.add((pc, tuple(stack), tuple(sorted(segments.items()))))
                word, pointer = struct.unpack_from('>II', ram, pc)
                op = word >> 24
                if op == 0xbc and word & 255 == 6 and not (word >> 8 & 0xffff) % 4:
                    slot = (word >> 8 & 0xffff)//4
                    if slot < 16 and pointer >> 24 in (0, 0x80, 0xa0):
                        segments[slot] = pointer & 0x1fffffff
                elif op == 6:
                    target = resolve(pointer)
                    if not 0 <= target <= len(ram)-8 or target % 8 or len(stack) >= 32:
                        break
                    if not word & 0x10000:
                        stack.append(pc+8)
                    pc = target
                    continue
                elif op == 0xb8:
                    if not stack:
                        break
                    pc = stack.pop()
                    continue
                elif op == 4 and (count := display_lists._vertex_count(word)) >= 4 and pointer >> 24 in segments:
                    addr = resolve(pointer)
                    if 0 <= addr <= len(ram)-16*count:
                        vertices = bytes(ram[addr:addr+16*count])
                        if len(set(vertices)) >= 8:
                            result.append((ram, pc, dict(segments), pointer >> 24, addr, vertices))
                            if len(result) >= 4096:
                                return result
                pc += 8
    return result


def regions(image, snapshots, *, check=lambda: None):
    """Require a task-reached list and all its vertex data to match one member."""
    observed = observations(snapshots, check)
    if not observed:
        return []
    result = []
    total, probes = 0, 0
    for base, entries in archives(image, check):
        for offset, packed, size, flags in entries:
            check()
            if flags != 0x04000000:
                continue
            probes += 1
            total += size
            if probes > 8192 or total > 256*1024*1024:
                return result
            data = unpack(image, base+offset, packed, size)
            if data is None:
                continue
            meshes, seen = [], set()
            for ram, pc, segments, slot, addr, vertices in observed:
                at = data.find(vertices)
                if at < 0 or data.find(vertices, at+1) >= 0 or addr-at != segments[slot]:
                    continue
                start = pc-segments[slot]
                if start < 0 or start >= len(data) or start % 8 or start in seen:
                    continue
                parsed = display_meshes.geometry(data, start, len(data), {slot: 0})
                if not parsed:
                    continue
                end, points, faces = parsed
                used = sorted({i for face in faces for i in face})
                if (len(faces) < 3 or not runtime_zip_models._nonplanar([points[i] for i in used])
                        or ram[pc:pc+end-start] != data[start:end]):
                    continue
                for command in range(start, end, 8):
                    word, pointer = struct.unpack_from('>II', data, command)
                    count = display_lists._vertex_count(word)
                    if count:
                        address = (pointer & 0xffffff)
                        if (pointer >> 24 != slot or address+16*count > len(data)
                                or segments[slot]+address+16*count > len(ram)
                                or data[address:address+16*count] != ram[segments[slot]+address:segments[slot]+address+16*count]):
                            break
                else:
                    seen.add(start)
                    meshes.append(dict(name=f'Mesh {len(meshes)+1}', offset=start, size=end-start,
                                       vertices=len(points), triangles=len(faces), slot=slot))
                    if len(meshes) >= 128:
                        break
            if meshes:
                result.append(dict(offset=base+offset, size=packed, expanded_size=size, kind='3d model', media='model',
                                   layout=LAYOUT, label='Runtime-backed compressed meshes', confidence='validated',
                                   meshes=meshes, vertices=sum(m['vertices'] for m in meshes),
                                   triangles=sum(m['triangles'] for m in meshes),
                                   digest=hashlib.sha256(image[base+offset:base+offset+packed]).hexdigest(),
                                   preview_settings=dict(source='rom', format='auto', offset=base+offset),
                                   reason='Reached display lists and their vertex loads match a bounded compressed resource.'))
    return result


def preview(image, asset, selection):
    start, size = asset['offset'], asset['size']
    if not 0 <= start <= len(image)-size or hashlib.sha256(image[start:start+size]).hexdigest() != asset['digest']:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    data = unpack(image, start, size, asset['expanded_size'])
    if data is None:
        raise formats.AssetError('The compressed model resource changed. Scan ROM Explorer again.')
    index = formats.integer(selection.get('mesh', 0), 'Mesh', 0, len(asset['meshes'])-1)
    item = asset['meshes'][index]
    result = display_meshes.preview(data, dict(offset=item['offset'], size=item['size'], label=asset['label'],
                                    address_maps=[(item['slot'], 0)], preview_settings=asset['preview_settings']), {})
    result['note'] = 'Local captured geometry; scene placement, materials and animation are separate.'
    return result
