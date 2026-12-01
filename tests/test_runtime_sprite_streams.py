"""Compressed sprite previews require a complete table and a captured palette."""
import struct

from decompassets import n64
from decompassets.n64 import runtime_sprite_streams as sprites


def fixture():
    pixels = bytes(range(256))
    packed = b''.join(b'\0'+pixels[i:i+8] for i in range(0,len(pixels),8)) + b'\1\0\0'
    header = struct.pack('>IHHHH',0,1,1,25,2)
    groups = struct.pack('>II',0,len(packed))+bytes(12)
    entry = struct.pack('>IIhhHHIHBB',0,len(packed),0,0,32,8,0,256,0,9)
    image = header+groups+entry+bytes(24)+b'\xff'*6+bytes(10)+packed
    palette = bytes(range(256))*2
    ram = bytearray(2048)
    commands = [(0xfd100000,0x80000400),(0xe8000000,0),(0xf5000100,0x07000000),
                (0xe6000000,0),(0xf0000000,0x073fc000),(0xe7000000,0),
                (0xfd48001f,0x80000200),(0xf5480800,0x07000000),(0xe6000000,0),
                (0xf4000000,0x0707c01c),(0xe7000000,0),(0xf5480800,0),
                (0xf2000000,0x0007c01c)]
    ram[0:len(commands)*8] = b''.join(struct.pack('>II',*cmd) for cmd in commands)
    ram[512:768] = pixels
    ram[1024:1536] = palette
    return image, bytes(ram), pixels, palette


def test_captured_indexed_sprite_preview():
    image, ram, pixels, palette = fixture()
    assets = sprites.regions(image,[ram])
    assert len(assets) == 1
    asset = assets[0]
    assert (asset['width'],asset['height']) == (32,8)
    assert bytes.fromhex(asset['palette']) == palette
    assert sprites.unpack(image[asset['offset']:asset['offset']+asset['size']],256) == pixels
    assert sprites.preview(image,asset,{})['data_url'].startswith('data:image/png;base64,')
    assert n64.preview(image,asset,{})['data_url'].startswith('data:image/png;base64,')


def test_rejects_changed_pixels_tables_and_invalid_backreferences():
    image, ram, _, _ = fixture()
    altered = bytearray(ram)
    altered[530] ^= 1
    assert not sprites.regions(image,[altered])
    damaged = bytearray(image)
    damaged[24+4] ^= 1
    assert not list(sprites.banks(damaged))
    assert sprites.unpack(b'\x01\x60',2) is None
    assert sprites.unpack(b'\x01\0\0',2) is None


def test_backreferences_and_exact_stream_extent():
    stream = b'\x0c' + b'ab' + b'\xfe\0\0'
    assert sprites.unpack(stream,4) == b'abab'
    assert sprites.unpack(stream+b'\0',4) is None
    assert sprites.unpack(stream,3) is None
    assert sprites.unpack(stream[:-1],4) is None


def grouped_fixture(groups):
    """Build valid grouped streams with a palette identifier per sprite."""
    entries, packed_groups, pixels = [], [], []
    cursor = 0
    for group in groups:
        payload = bytearray()
        for value, palette_id in group:
            raw = bytes((i + value) % 256 for i in range(128))
            packed = b''.join(b'\0' + raw[i:i+8] for i in range(0, len(raw), 8)) + b'\1\0\0'
            entries.append(struct.pack('>IIhhHHIHBB', len(payload), len(packed), 0, 0, 16, 8, palette_id, 256, 0, 9))
            payload.extend(packed)
            pixels.append(raw)
        packed_groups.append((cursor, bytes(payload)))
        cursor += len(payload)
    header = struct.pack('>IHHHH', 0, len(entries), len(groups), 25, 2)
    directory = b''.join(struct.pack('>II', offset, len(payload)) for offset, payload in packed_groups)
    image = header + directory + bytes(12) + b''.join(entries) + bytes(24) + b'\xff'*6 + bytes(10)
    image += b''.join(payload for _, payload in packed_groups)
    return image, pixels


def captured(pixels, indices, palette):
    import hashlib

    return {(16, 8, hashlib.sha256(pixels[i]).digest()): {palette} for i in indices}


def test_repeated_captured_group_palettes_expose_other_sprites(monkeypatch):
    image, pixels = grouped_fixture([[(1, 5), (2, 5), (3, 5), (4, 6)]])
    palette = bytes(range(256))*2
    monkeypatch.setattr(sprites, 'observations', lambda ram, check, *, variants=False: ram)
    assets = sprites.regions(image, [captured(pixels, [0, 1], palette)])
    assert [a['confidence'] for a in assets].count('validated') == 2
    inferred = [a for a in assets if a['confidence'] == 'inferred']
    assert len(inferred) == 1
    assert len(inferred[0]['palette_evidence_offsets']) == 2
    assert sprites.preview(image, inferred[0], {})['media'] == 'image'
    assert 'runtime use are inferred' in inferred[0]['reason']


def test_group_palette_inference_refuses_weak_or_conflicting_evidence(monkeypatch):
    palette = bytes(range(256))*2
    other = bytes(reversed(range(256)))*2
    monkeypatch.setattr(sprites, 'observations', lambda ram, check, *, variants=False: ram)
    image, pixels = grouped_fixture([[(1, 5), (2, 5), (3, 5)]])
    assert not [a for a in sprites.regions(image, [captured(pixels, [0], palette)]) if a['confidence'] == 'inferred']
    mixed = captured(pixels, [0], palette) | captured(pixels, [1], other)
    assert not [a for a in sprites.regions(image, [mixed]) if a['confidence'] == 'inferred']
    ambiguous = captured(pixels, [0, 1], palette)
    ambiguous[next(iter(ambiguous))].add(other)
    assert not [a for a in sprites.regions(image, [ambiguous]) if a['confidence'] == 'inferred']
    duplicate, pixels = grouped_fixture([[(1, 5), (1, 5), (2, 5), (3, 5)]])
    assert not [a for a in sprites.regions(duplicate, [captured(pixels, [0, 2], palette)]) if a['confidence'] == 'inferred']
    separate, pixels = grouped_fixture([[(1, 5), (3, 5)], [(2, 5), (4, 5)]])
    assert not [a for a in sprites.regions(separate, [captured(pixels, [0, 2], palette)]) if a['confidence'] == 'inferred']


def test_one_snapshot_keeps_multiple_palette_variants_for_same_pixels():
    _, original, _, palette = fixture()
    ram = bytearray(original)
    commands = bytearray(ram[:13*8])
    struct.pack_into('>I', commands, 4, 0x80000600)
    ram[128:128+len(commands)] = commands
    other = bytes(reversed(range(256)))*2
    ram[0x600:0x800] = other
    captured = sprites.observations(bytes(ram), lambda: None, variants=True)
    assert len(captured) == 1
    assert next(iter(captured.values())) == {palette, other}
    legacy = sprites.observations(bytes(ram), lambda: None)
    assert next(iter(legacy.values())) == palette
