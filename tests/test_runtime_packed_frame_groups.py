import struct

from decompassets.n64 import runtime_packed_frame_groups as groups


def fixture():
    raw = b'\xff\xff'+b''.join(struct.pack('>HHH', 4, 4, 16*i) for i in range(8))+b'\xff\xff'
    rows, values, total, end = groups.table(raw, 2)
    ram = bytearray(512)
    for index, value in values.items():
        struct.pack_into('>H', ram, 128+2*index, value)
    return raw, rows, values, total, end, ram


def test_table_reconstructs_every_runtime_entry():
    raw, rows, values, total, end, ram = fixture()
    assert len(rows) == 8 and total == 32 and end == len(raw)
    assert [values[i] for i in range(16)] == [0, 1, 2, 3]*4
    assert groups._runtime(values, [bytes(ram)])
    ram[128+2*120] ^= 1
    assert not groups._runtime(values, [bytes(ram)])


def test_rejects_unbounded_overlapping_or_ambiguous_tables():
    raw, _, values, _, _, ram = fixture()
    assert groups.table(raw[:-2], 2) is None
    assert groups.table(b'\0\0'+raw[2:], 2) is None
    broken = bytearray(raw)
    struct.pack_into('>H', broken, 2+6+4, 0)
    assert groups.table(broken, 2) is None
    assert not groups._runtime(values, [bytes(ram)+bytes(ram)])


def test_discovery_requires_table_and_packed_frames_to_agree(monkeypatch):
    raw, _, _, total, _, ram = fixture()
    unique, stride, vertices = 16, 16*6, 20
    header = total*stride
    image = bytearray(header+6+vertices*2)
    struct.pack_into('>IH', image, header, vertices, unique)
    pose = dict(meshes=[dict(source_header=header, vertices=vertices, frames=[stride, 2*stride])])
    monkeypatch.setattr(groups, '_streams', lambda *_: [(0, {'end': 64}, raw)])
    found = groups.discover(bytes(image), [bytes(ram)], {4: [pose]})
    assert found[4]['count'] == total
    assert found[4]['table'] == 2
    pose['meshes'][0]['frames'] = [stride+1, 2*stride]
    assert not groups.discover(bytes(image), [bytes(ram)], {4: [pose]})
    pose['meshes'][0]['frames'] = [stride, 5*stride]
    assert not groups.discover(bytes(image), [bytes(ram)], {4: [pose]})
