"""Model evidence needs real submitted triangles and consistent coverage."""
import hashlib
import struct

from decompassets.n64 import indexed_lzw, indexed_lzw_models
from decompassets.n64 import runtime_lzw_model_evidence as evidence


def fixture(monkeypatch):
    raw = bytearray(10 * 36)
    source = []
    for i in range(10):
        # Irregular quads avoid treating a repeated grid as independent proof.
        x, y, z = i*31, i*i+3, i*7
        quad = ((x, y, z), (x+5+i, y, z), (x+5+i, y+9+i, z+1), (x, y+9+i, z+1))
        source.append(quad)
        for j, point in enumerate(quad):
            struct.pack_into('>3h', raw, i*36+j*8, *point)
    raw = bytes(raw)
    asset = dict(offset=0, size=4, digest=hashlib.sha256(raw).hexdigest(), layout=indexed_lzw_models.LAYOUT,
                 meshes=[dict(offset=0, count=10)])
    monkeypatch.setattr(indexed_lzw, 'decode', lambda data: (raw, len(data)))
    monkeypatch.setattr(indexed_lzw_models, '_objects', lambda data: asset['meshes'])
    ram = bytearray(0x4000)
    name = b'RSP Gfx ucode F3DLX 1.23 Nintendo.\0'
    ram[0x100:0x100+len(name)] = name
    task = [0]*16
    task[0], task[6], task[7], task[12] = 1, 0x100, 128, 0x500
    task = struct.pack('>16I', *task)
    commands = []
    for i, quad in enumerate(source[:8]):
        address = 0x1000 + i*64
        for j, point in enumerate(quad):
            struct.pack_into('>3h', ram, address+j*16, *(point[k]+(10, 20, 30)[k] for k in range(3)))
        commands.extend(((0x0400103f, 0x80000000 | address), (0xb1020006, 0x00020604)))
    trace = b''.join(struct.pack('>II', *command) for command in commands)
    monkeypatch.setattr(evidence.runtime_task_textures, '_trace_f3dex1', lambda *args, **kwargs: trace)
    return bytes(ram), task, trace, asset


def test_most_of_mesh_must_match_submitted_triangles_at_one_translation(monkeypatch):
    ram, task, trace, asset = fixture(monkeypatch)
    result = evidence.corroborate(b'abcd', [(ram, task)], [asset])
    assert result[0]['runtime_evidence'] == [dict(mesh=0, observed_quads=8, source_quads=10, translation=[10, 20, 30])]
    assert 'runtime_evidence' not in asset
    monkeypatch.setattr(evidence.runtime_task_textures, '_trace_f3dex1', lambda *args, **kwargs: trace[:-16])
    assert not evidence.corroborate(b'abcd', [(ram, task)], [asset])


def test_triangle_topology_cache_slot_and_ucode_are_required(monkeypatch):
    ram, task, trace, asset = fixture(monkeypatch)
    invalid = bytearray(trace)
    for i in range(0, len(invalid), 16):
        struct.pack_into('>I', invalid, i, 0x0402103f)  # vertex cache slot 1, not slot 0
    monkeypatch.setattr(evidence.runtime_task_textures, '_trace_f3dex1', lambda *args, **kwargs: bytes(invalid))
    assert not evidence.corroborate(b'abcd', [(ram, task)], [asset])
    invalid = bytearray(trace)
    for i in range(0, len(invalid), 16):
        struct.pack_into('>II', invalid, i+8, 0xb1020000, 0x00020604)  # degenerate triangle
    monkeypatch.setattr(evidence.runtime_task_textures, '_trace_f3dex1', lambda *args, **kwargs: bytes(invalid))
    assert not evidence.corroborate(b'abcd', [(ram, task)], [asset])
    assert not evidence.corroborate(b'abcd', [(ram, bytes(64))], [asset])


def test_resource_integrity_is_required(monkeypatch):
    ram, task, _, asset = fixture(monkeypatch)
    assert not evidence.corroborate(b'abcd', [(ram, task)], [dict(asset, digest='0'*64)])


def test_preview_reports_only_the_selected_mesh_evidence(monkeypatch):
    ram, task, _, asset = fixture(monkeypatch)
    annotated, = evidence.corroborate(b'abcd', [(ram, task)], [asset])
    monkeypatch.setattr(indexed_lzw_models, '_mesh', lambda *args: ([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [(0, 1, 2)]))
    result = indexed_lzw_models.preview(b'abcd', annotated, {})
    assert result['details']['runtime_observed_quads'] == 8
    assert result['details']['runtime_source_quads'] == 10
    assert 'Other geometry, materials and animation remain unverified' in result['note']
    assert 'runtime_observed_quads' not in indexed_lzw_models.preview(b'abcd', asset, {})['details']


def test_different_translations_cannot_be_combined(monkeypatch):
    ram, task, _, asset = fixture(monkeypatch)
    ram = bytearray(ram)
    for i in range(4, 8):
        for j in range(4):
            at = 0x1000 + i*64 + j*16
            x, y, z = struct.unpack_from('>3h', ram, at)
            struct.pack_into('>3h', ram, at, x+100, y, z)
    assert not evidence.corroborate(b'abcd', [(bytes(ram), task)], [asset])
