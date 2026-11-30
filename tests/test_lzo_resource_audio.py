"""A named compressed control and its raw wave member, built from synthetic data."""
import base64
import struct
import zlib

import pytest

from decompassets.formats import AssetError
from decompassets.n64 import (
    libmus_song,
    lzari,
    lzo_resource_animation,
    lzo_resource_audio,
    lzo_resource_textures,
    ptr_audio,
)

from .test_ptr_audio import _PACKED_SONG, fixture, wav


def _literal(data):
    count = len(data)-18
    extension = bytearray()
    while count > 255:
        extension.append(0)
        count -= 255
    return b'\0' + bytes(extension) + bytes([count]) + data + b'\x11\0\0'


def archive(extra=()):
    original = fixture()
    control = original[64:64+ptr_audio.bank(original, 64)['size']]
    assert 18 <= len(control) <= 273
    packed = _literal(control)
    files = [(b'test.ptr', control, packed, 4), (b'test.wbk', original[320:], original[320:], 5),
             (b'extra1.bin', b'1234', b'1234', 5), (b'extra2.bin', b'5678', b'5678', 5), *extra]
    payload = bytearray(b'fs\x02\x05' + bytes(12))
    entries = []
    for name, decoded, data, kind in files:
        payload.extend(bytes(-len(payload) % 8))
        entries.append((name, len(decoded), len(payload), kind, len(data)))
        payload.extend(data)
    payload.extend(bytes(-len(payload) % 8))
    table = len(payload)
    struct.pack_into('>3I', payload, 4, 0, table, len(files))
    for name, decoded, offset, kind, size in entries:
        payload.extend(name.ljust(24, b'\0') + struct.pack('>4I', decoded, offset, kind, size))
    return bytes(payload), entries


def legacy_archive(texture, extra=()):
    files = [(b'a.wms', texture, _literal(texture), 4)]
    files.extend((f'file{i}.bin'.encode(), b'abcd', b'abcd', 5) for i in range(7))
    files.extend(extra)
    size = 16+len(files)*48
    payload = bytearray(struct.pack('>4I', size, size, len(files), 0)) + bytes(size-16)
    for index, (name, decoded, data, kind) in enumerate(files):
        payload.extend(bytes(-len(payload) % 8))
        at = 16+index*48
        payload[at:at+32] = name.ljust(32, b'\0')
        struct.pack_into('>4I', payload, at+32, len(decoded), len(payload), kind, len(data))
        payload.extend(data)
    return bytes(payload)


def test_legacy_raw_songs_require_repeated_named_bank_records():
    original = fixture(pcm=True, loop=True)
    control = original[64:64+ptr_audio.bank(original, 64)['size']]
    track = bytes.fromhex('81 00 00 18 80')
    song = struct.pack('>12I', 2, 24, 32, 40, 48, 48, 48, 0, 0, 0, 0, 0)+track
    assert libmus_song.song(song, {0}) is None
    assert libmus_song.song(song, {0}, allow_single=True)['channels'] == 1
    extras = [(b'bank.ptr', control, control, 5), (b'bank.wbk', original[320:], original[320:], 5)]
    extras.extend((f'song{i}.bin'.encode(), song, song, 5) for i in range(4))
    prefix = bytearray(0x200)
    names = [b'bank', *(f'song{i}'.encode() for i in range(4)), *(f'label{i}'.encode() for i in range(4))]
    offsets = {}
    at = 0x20
    for name in names:
        offsets[name] = at
        prefix[at:at+len(name)] = name
        at += (len(name)+4)//4*4
    for i in range(4):
        struct.pack_into('>4I', prefix, 0x100+i*16, 0x80000000+offsets[f'label{i}'.encode()],
                         0x80000000+offsets[b'bank'], 0x80000000+offsets[f'song{i}'.encode()], 8)
    header = struct.pack('>16I', 0, 0, 2, 2, 0, 0, 3, 24, 0, 0, 1, 1, 0, 0, 0x3f800000, 0x3f800000)
    image = bytes(prefix)+legacy_archive(header+bytes(8), extras)
    banks = lzo_resource_audio.regions(image)
    assert len(banks) == 1 and any(wav(ptr_audio.preview(image, banks[0], {'sample': 0}))[2])
    songs = lzo_resource_audio.songs(image, banks)
    assert len(songs) == 4
    assert all(any(wav(libmus_song.preview(image, asset, {'sample': 0}))[2]) for asset in songs)
    broken = bytearray(image)
    broken[songs[0]['offset']+1] ^= 1
    with pytest.raises(AssetError):
        libmus_song.preview(broken, songs[0], {'sample': 0})
    broken = bytearray(image)
    broken[0x100+12] = 1
    assert not lzo_resource_audio.songs(broken, banks)


@pytest.mark.parametrize('flag,mode,pixels,palette,alpha', [
    (0, 'CI8', b'\x00\x01\x01\x00\x01\x00', bytes.fromhex('0001ffff')+bytes(508), b''),
    (21, 'CI8', b'\x00\x01\x01\x00\x01\x00', bytes.fromhex('0001ffff')+bytes(508), bytes.fromhex('0f80 1230')),
    (22, 'CI4', bytes.fromhex('0110 1000'), bytes.fromhex('0001ffff')+bytes(28), bytes.fromhex('0f80 1230')),
])
def test_legacy_resource_directory_and_indexed_images(flag, mode, pixels, palette, alpha):
    header = struct.pack('>16I', 0, 0, 3, 2, 0, 0, 3, flag, 0, 0, 1, 1, 0, 0, 0x3f800000, 0x3f800000)
    data = header+pixels+bytes(-len(pixels) % 8)+palette+alpha
    image = legacy_archive(data)
    directory, = lzo_resource_audio.directories(image)
    assert len(directory) == 8
    asset, = lzo_resource_textures.regions(image)
    assert asset['preview_settings']['display_format'] == mode
    result = lzo_resource_textures.preview(image, asset, {})
    assert result['data_url'].startswith('data:image/png;base64,')
    if alpha:
        assert 'inferred alpha' in result['details']['note']
    broken = bytearray(image)
    broken[8:12] = (7).to_bytes(4, 'big')
    assert not list(lzo_resource_audio.directories(broken))


def test_named_lzo_control_and_wave_pair_are_bounded_and_playable():
    image, entries = archive()
    bank, = lzo_resource_audio.regions(image)
    assert len(bank['samples']) == 2
    rate, frames, samples = wav(ptr_audio.preview(image, bank, {'sample': 0}))
    assert rate == 22050 and frames and any(samples)
    damaged = bytearray(image)
    damaged[entries[1][2]+16] = 0x0f
    assert not lzo_resource_audio.regions(damaged)
    assert not lzo_resource_audio.regions(image[:-1])
    damaged = bytearray(image)
    damaged[entries[0][2]+12] ^= 1
    with pytest.raises(AssetError):
        ptr_audio.preview(damaged, bank, {'sample': 0})


def test_directory_requires_unique_names_and_matching_wave_files():
    image, _ = archive()
    table = int.from_bytes(image[8:12], 'big')
    damaged = bytearray(image)
    damaged[table+40:table+64] = b'test.ptr'.ljust(24, b'\0')
    assert not list(lzo_resource_audio.directories(damaged))
    damaged = bytearray(image)
    damaged[table+40:table+64] = b'other.wbk'.ljust(24, b'\0')
    assert not lzo_resource_audio.regions(damaged)


def test_directory_ignores_bytes_after_filename_terminators():
    image, _ = archive()
    table = int.from_bytes(image[8:12], 'big')
    dirty = bytearray(image)
    dirty[table+len(b'test.ptr')+1:table+24] = b'old/source/path'[:24-len(b'test.ptr')-1]
    banks = lzo_resource_audio.regions(dirty)
    assert len(banks) == 1
    assert any(wav(ptr_audio.preview(dirty, banks[0], {'sample': 0}))[2])
    dirty[table:table+24] = b'a'*24
    assert not list(lzo_resource_audio.directories(dirty))


def test_named_compressed_song_uses_only_its_matching_bank_and_checks_changes():
    song, _ = lzari.unpack(_PACKED_SONG)
    image, entries = archive([(b'test.bin', song, _literal(song), 4)])
    banks = lzo_resource_audio.regions(image)
    asset, = lzo_resource_audio.songs(image, banks)
    assert any(wav(libmus_song.preview(image, asset, {'sample': 0}))[2])
    damaged = bytearray(image)
    damaged[entries[-1][2]+12] ^= 1
    with pytest.raises(AssetError):
        libmus_song.preview(damaged, asset, {'sample': 0})
    image, _ = archive([(b'other.bin', song, _literal(song), 4)])
    assert not lzo_resource_audio.songs(image, lzo_resource_audio.regions(image))


def test_named_effects_skip_empty_tracks_without_shifting_selection():
    silent = b'\x80'
    playing = bytes.fromhex('81 00 00 18 80')
    start = 40
    raw = (struct.pack('>10I', 2, 2, 1, 0, 0, start+len(silent)+len(playing),
                       start, 100, start+len(silent), 100)
           + silent + playing + struct.pack('>H', 0))
    image, _ = archive([(b'test.bfx', raw, _literal(raw), 4)])
    asset, = lzo_resource_audio.songs(image, lzo_resource_audio.regions(image))
    assert asset['sequence_indices'] == [1]
    assert asset['samples'][0]['label'] == 'Effect 2'
    assert any(wav(libmus_song.preview(image, asset, {'sample': 0}))[2])


def test_numbered_effect_pair_resolves_only_a_valid_shared_bank():
    track = bytes.fromhex('81 00 00 18 80')
    raw = struct.pack('>8I', 1, 1, 1, 0, 0, 32+len(track), 32, 100)+track+struct.pack('>H', 0)
    original = fixture()
    control = original[64:64+ptr_audio.bank(original, 64)['size']]
    extras = [(b'pair3.bfx', raw, _literal(raw), 4), (b'pair4.bfx', raw, _literal(raw), 4),
              (b'pair34.ptr', control, _literal(control), 4),
              (b'pair34.wbk', original[320:], original[320:], 5)]
    image, _ = archive(extras)
    assets = lzo_resource_audio.songs(image, lzo_resource_audio.regions(image))
    assert len(assets) == 2
    assert all('shared' in asset['reason'] for asset in assets)
    assert all(any(wav(libmus_song.preview(image, asset, {'sample': 0}))[2]) for asset in assets)
    image, _ = archive(extras[:1]+extras[2:])
    assert not lzo_resource_audio.songs(image, lzo_resource_audio.regions(image))


def test_song_bank_table_requires_consistent_pointer_rows():
    image = bytearray(256)
    strings = [b'one', b'two', b'three', b'four', b'first', b'second']
    locations = {}
    at = 4
    for name in strings:
        locations[name] = at
        image[at:at+len(name)] = name
        at += (len(name)+4)//4*4
    for index, name in enumerate(strings[:4]):
        bank = strings[4+index%2]
        struct.pack_into('>4I', image, 96+16*index, 0x80000000+locations[name],
                         *([0x80000000+locations[bank]]*3))
    directory = {name+b'.bin': (0, 0, 0, 4) for name in strings[:4]}
    directory.update({name+b'.ptr': (index+1, 0, 0, 4) for index, name in enumerate(strings[4:])})
    banks = {1: {}, 2: {}}
    matches = lzo_resource_audio._song_banks(image, directory, banks, lambda: None)
    assert matches == {name: strings[4+index%2] for index, name in enumerate(strings[:4])}
    image[96+16*2+15] ^= 1
    assert not lzo_resource_audio._song_banks(image, directory, banks, lambda: None)


def test_named_animation_clips_validate_positions_rotations_and_records():
    points = struct.pack('>6f', 0, 1, 2, 3, 4, 5)
    quaternion = struct.pack('>4f', 0, 0, 0, 1)
    raw = points+quaternion*4
    packed = points+quaternion*2+bytes(8)
    table = (bytes(4)+struct.pack('>4I', 2, 2, 32, 0)
             +struct.pack('>4I', 2, 2, 32+len(raw), 1))
    data = table+raw+packed
    image, entries = archive([(b'motion.ani', data, data, 5)])
    assets = lzo_resource_animation.regions(image)
    assert len(assets) == 2
    assert lzo_resource_animation.preview(image, assets[1], {})['geometry']['vertices'] == [[0, 1, 2], [3, 4, 5]]
    broken = bytearray(image)
    broken[assets[1]['record_offset']] ^= 1
    with pytest.raises(AssetError):
        lzo_resource_animation.preview(broken, assets[1], {})
    broken = bytearray(image)
    broken[entries[-1][2]+36+24:entries[-1][2]+36+40] = bytes(16)
    assert not lzo_resource_animation.regions(broken)


@pytest.mark.parametrize('flag,pixels,palette,format_name', [
    (0, bytes([0, 1, 1, 0]), bytes.fromhex('0001ffff')+bytes(508), 'ci8'),
    (8, bytes.fromhex('f80107c1003fffff'), b'', 'rgba5551-be'),
    (16, bytes.fromhex('0100'), bytes.fromhex('0001ffff')+bytes(28), 'ci4'),
    (24, bytes([0, 64, 128, 255]), b'', 'i8'),
])
def test_named_lzo_texture_formats_and_changed_resource(flag, pixels, palette, format_name):
    header = b'wn\x02\x04' + struct.pack('>3I', flag, 2, 2) + bytes(16)
    padding = bytes(-len(pixels) % 8) if palette else b''
    data = header+pixels+padding+palette
    image, entries = archive([(b'image.wms', data, _literal(data), 4)])
    asset, = lzo_resource_textures.regions(image)
    assert asset['preview_settings']['display_format'] == format_name.upper()
    result = lzo_resource_textures.preview(image, asset, {})
    assert result['data_url'].startswith('data:image/png;base64,')
    broken = bytearray(image)
    broken[entries[-1][2]+8] ^= 1
    with pytest.raises(AssetError):
        lzo_resource_textures.preview(broken, asset, {})


def test_named_texture_rejects_wrong_dimensions_or_incomplete_palette():
    header = b'wn\x02\x04' + struct.pack('>3I', 0, 2, 2) + bytes(16)
    data = header+bytes(8)+bytes(510)
    image, _ = archive([(b'image.wms', data, _literal(data), 4)])
    assert not lzo_resource_textures.regions(image)


def test_named_multiplane_image_shows_color_and_discloses_the_unrendered_plane():
    header = b'wn\x02\x04' + struct.pack('>3I', 19, 2, 2) + bytes(16)
    data = header + bytes.fromhex('f80007c1003fffff') + bytes.fromhex('1234')
    image, _ = archive([(b'image.wms', data, _literal(data), 4)])
    asset, = lzo_resource_textures.regions(image)
    result = lzo_resource_textures.preview(image, asset, {})
    assert result['data_url'].startswith('data:image/png;base64,')
    assert 'not rendered' in result['details']['note']
    truncated = header+data[32:-1]
    broken, _ = archive([(b'image.wms', truncated, _literal(truncated), 4)])
    assert not lzo_resource_textures.regions(broken)


def test_named_multiplane_image_uses_consistent_four_bit_alpha():
    header = b'wn\x02\x04' + struct.pack('>3I', 19, 3, 2) + bytes(16)
    colors = bytes.fromhex('f80007c1003fffff0001f801')
    data = header+colors+bytes(4)+bytes.fromhex('0f80 1230')
    options = lzo_resource_textures._layout(data)
    assert list(lzo_resource_textures._alpha_plane(data, options)) == [0, 255, 136, 17, 34, 51]
    image, _ = archive([(b'image.wms', data, _literal(data), 4)])
    asset, = lzo_resource_textures.regions(image)
    assert 'inferred alpha' in asset['reason']
    result = lzo_resource_textures.preview(image, asset, {})
    assert 'inferred alpha' in result['details']['note']
    png = base64.b64decode(result['data_url'].split(',')[1])
    length = int.from_bytes(png[33:37], 'big')
    rows = zlib.decompress(png[41:41+length])
    assert [rows[i] for i in (4, 8, 12, 17, 21, 25)] == [0, 255, 136, 17, 34, 51]


@pytest.mark.parametrize('flag,mode,pixels', [(17, 'I4', b'\x12\x34'), (24, 'I8', b'\x12\x34\x56\x78')])
def test_named_intensity_image_accepts_aligned_padding(flag, mode, pixels):
    header = b'wn\x02\x04' + struct.pack('>3I', flag, 2, 2) + bytes(16)
    data = header+pixels+bytes(-len(pixels) % 8)
    image, _ = archive([(b'image.wms', data, _literal(data), 4)])
    asset, = lzo_resource_textures.regions(image)
    assert asset['preview_settings']['display_format'] == mode
    result = lzo_resource_textures.preview(image, asset, {})
    assert result['data_url'].startswith('data:image/png;base64,')
    if flag == 17:
        assert 'transparency' in result['details']['note']
