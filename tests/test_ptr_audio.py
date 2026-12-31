"""Pointer bank fixtures contain homemade predictor books and waveform frames."""
import base64
import io
import struct
import wave

import pytest

from decompassets.formats import AssetError
from decompassets.n64 import ptr_audio


def fixture(*,frames=2,pcm=False,loop=False):
    control=bytearray(256);control[:16]=ptr_audio.MAGIC;control[20:32]=b'synthetic\0\0\0'
    struct.pack_into('>4I',control,32,2,232,236,224)
    struct.pack_into('>2I',control,224,48,112);control[232:234]=bytes([48,244])
    raw=(b'\0\1\xff\xfe'*4) if pcm else bytes([0,0x12,0x34,0x56,0x78,0x9a,0xbc,0xde,0xf0])*frames
    second=(16+len(raw)+15)//16*16
    for at,base,book in [(48,16,72),(112,second,136)]:
        struct.pack_into('>II',control,at,base,len(raw));control[at+8]=1 if pcm else 0
        struct.pack_into('>II',control,at+12,176 if loop else 0,0 if pcm else book)
        if not pcm:struct.pack_into('>II',control,book,2,1)
    if loop:struct.pack_into('>III',control,176,0,8 if pcm else frames*16,0xffffffff)
    table=ptr_audio.WAVES+raw+bytes(second-16-len(raw))+raw
    return bytes(64)+control+table


def wav(result):
    with wave.open(io.BytesIO(base64.b64decode(result['data_url'].split(',')[1])),'rb') as stream:return stream.getframerate(),stream.getnframes(),stream.readframes(stream.getnframes())


def test_ambiguous_missing_and_invalid_wave_tables_remain_unplayable():
    image=fixture()
    for data in [image[:320],image[:336]+b'\x0f'+image[337:]]:
        assets=ptr_audio.regions(data)
        assert len(assets)==1 and assets[0]['samples']==[] and assets[0]['table_confidence']=='unresolved'
        with pytest.raises(AssetError,match='no uniquely fitting'):ptr_audio.preview(data,assets[0],{})


def test_control_followed_by_aligned_wave_table_is_local_pair(monkeypatch):
    image = fixture()
    bank, *_ = ptr_audio.regions(image+bytes(16)+image[320:])
    assert bank['table_offset'] == 320
    assert bank['table_confidence'] == 'adjacent wave and control pair'
    assert any(wav(ptr_audio.preview(image, bank, {'sample': 0}))[2])
    # Earlier unrelated banks can exhaust the global table-search budget.
    monkeypatch.setattr(ptr_audio, 'MAX_FRAME_CHECKS', 4)
    bank, *_ = ptr_audio.regions(image)
    assert bank['table_offset'] == 320


def test_stale_alignment_belongs_to_a_bank_whose_end_the_program_names():
    image = bytearray(fixture())
    end = 64+ptr_audio.bank(image, 64)['size']
    assert end == 308
    image[end:320] = b'\x5a'*12
    assert ptr_audio.regions(image)[0]['size'] == end-64  # nothing says the bytes are the bank's
    struct.pack_into('>2I', image, 2, 64, 320)
    assert ptr_audio.regions(image)[0]['size'] == end-64  # not a word-aligned pair
    image[:12] = struct.pack('>3I', 0, 64, 320)
    bank = ptr_audio.regions(image)[0]
    assert bank['size'] == 256
    assert any(wav(ptr_audio.preview(image, bank, {'sample': 0}))[2])
    image[end:320] = bytes(12)
    assert ptr_audio.regions(image)[0]['size'] == end-64  # zeros are padding already


def test_inline_lzo_controls_pair_only_with_aligned_waves():
    from .test_lzo_resource_audio import _literal

    original = fixture()
    control = original[64:64+ptr_audio.bank(original, 64)['size']]
    packed = _literal(control)
    start = bytes(64)
    padding = bytes((-len(packed)) % 8)
    image = start + packed + padding + original[320:]
    bank, *_ = ptr_audio.regions(image)
    assert bank['control_codec'] == 'lzo1x'
    assert bank['table_offset'] == len(start)+len(packed)+len(padding)
    assert len(bank['samples']) == 2
    assert any(wav(ptr_audio.preview(image, bank, {'sample': 0}))[2])
    if padding:
        trailer = bytearray(image)
        trailer[len(start)+len(packed)] = 1
        assert len(ptr_audio.regions(trailer)[0]['samples']) == 2
        damaged = bytearray(image)
        damaged[len(start)+len(packed)] = 2
        assert not [asset for asset in ptr_audio.regions(damaged) if asset.get('control_codec') == 'lzo1x']


def test_adjacent_banks_share_a_bounded_validation_budget(monkeypatch):
    image = fixture()[64:]
    image += bytes((-len(image))%16) + image
    monkeypatch.setattr(ptr_audio, 'MAX_FRAME_CHECKS', 4)
    banks = [a for a in ptr_audio.regions(image) if a.get('bank_offset') == a['offset']]
    assert len(banks) == 2
    assert banks[0]['table_confidence'] == 'adjacent wave and control pair'
    assert banks[1]['table_confidence'] == 'unresolved'


@pytest.mark.parametrize('offset,value',[(16,0x80000000),(32,999999),(36,0xfffffffc),(44,0xfffffffc),(72,3),(76,9),(48+16,0xfffffffc)])
def test_invalid_relocated_graphs_and_books_are_rejected(offset,value):
    data=bytearray(fixture());struct.pack_into('>I',data,64+offset,value)
    assert ptr_audio.regions(data)==[]


def test_bad_flags_loops_tuning_and_sample_bounds_are_not_classified():
    for offset,value in [(64+48+9,1),(64+236+1,1)]:
        data=bytearray(fixture());data[offset]=value;assert ptr_audio.regions(data)==[]
    data=bytearray(fixture(loop=True));struct.pack_into('>I',data,64+176+4,99999)
    assert ptr_audio.regions(data)==[]
    data=bytearray(fixture());struct.pack_into('>I',data,64+48,0xfffffff0)
    assets=ptr_audio.regions(data);assert len(assets)==1 and not assets[0]['samples']


def test_one_bad_loop_in_large_bank_omits_only_that_sample():
    count = 17
    control = bytearray(208 + count*104)
    control[:16] = ptr_audio.MAGIC
    struct.pack_into('>4I', control, 32, count, 116, 136, 48)
    for index in range(count):
        at = 208 + index*104
        struct.pack_into('>I', control, 48 + index*4, at)
        struct.pack_into('>II', control, at, 16+index*32, 18)
        struct.pack_into('>II', control, at+12, at+60 if index == 0 else 0, at+20)
        struct.pack_into('>II', control, at+20, 2, 1)
    struct.pack_into('>III', control, 208+60, 16, 48, 0xffffffff)
    image = bytes(64)+control+ptr_audio.WAVES+bytes(count*32)
    bank = ptr_audio.bank(image, 64)
    assert len(bank['samples']) == 16 and bank['skipped_invalid_loops'] == 1
    assets = ptr_audio.regions(image)
    assert len(assets[0]['samples']) == 16 and assets[0]['skipped_invalid_loops'] == 1
    assert 'omitted' in assets[0]['reason']
    assert all(item['instrument'] != 0 for item in assets[0]['samples'])

    # A second bad loop or one whose start already exceeds the sample stays invalid.
    broken = bytearray(image)
    struct.pack_into('>I', broken, 64+208+104+12, 208+104+60)
    struct.pack_into('>III', broken, 64+208+104+60, 16, 48, 0xffffffff)
    with pytest.raises(ptr_audio.audio.BankError):
        ptr_audio.bank(broken, 64)
    struct.pack_into('>I', broken, 64+208+104+12, 0)
    struct.pack_into('>I', broken, 64+208+60, 33)
    with pytest.raises(ptr_audio.audio.BankError):
        ptr_audio.bank(broken, 64)


def test_budget_cancellation_and_preview_limits(monkeypatch):
    def stop():raise RuntimeError('Stopped')
    with pytest.raises(RuntimeError,match='Stopped'):ptr_audio.regions(fixture(),check=stop)
    monkeypatch.setattr(ptr_audio,'MAX_FRAME_CHECKS',1)
    assert not ptr_audio.regions(fixture())[0]['samples']
    monkeypatch.setattr(ptr_audio,'MAX_FRAME_CHECKS',100000)
    image=fixture(frames=2000);asset=ptr_audio.regions(image)[0]
    result=ptr_audio.preview(image,asset,{'rate':1000})
    assert result['details']['truncated'] and wav(result)[1]==30000
    for options in [{'sample':2},{'rate':999},{'rate':192001}]:
        with pytest.raises(AssetError):ptr_audio.preview(image,asset,options)


def test_wrong_table_checks_short_samples_before_spending_shared_budget():
    image = bytes(16)+bytes(9*100)+bytes([0x0f])+bytes(8)
    info = {'offset': len(image)+16, 'size': 0, 'samples': [
        {'relative_offset': 16, 'size': 900, 'encoded_size': 900,
         'codec': 'N64 VADPCM', 'predictors': 1},
        {'relative_offset': 916, 'size': 9, 'encoded_size': 9,
         'codec': 'N64 VADPCM', 'predictors': 1},
    ]}
    budget = [2]
    assert not ptr_audio.fits(image, info, 0, budget, lambda: None)
    assert budget == [1]


def test_raw_song_preview_mixes_wave_bank_and_validates_table():
    from decompassets.n64 import libmus_song

    bank = fixture(pcm=True, loop=True)
    bank += bytes((-len(bank))%4)
    first = bytes.fromhex('81 01 85 78 8d f4 86 00 0c 48 18 80')
    second = bytes.fromhex('81 01 9c fe a6 00 40 18 80')
    tracks = struct.pack('>12I', 2,24,32,40,48,48,48,48+len(first),0,0,0,0)
    image = bank+tracks+first+second
    asset, = libmus_song.regions(image, ptr_audio.regions(image))
    assert libmus_song.preview(image, asset, {})['fields']['Notes'] == 2
    result = libmus_song.preview(image, asset, dict(sample=0))
    assert result['details']['channels'] == 2
    assert result['details']['mixed_notes'] == 1
    assert any(wav(result)[2])
    broken = image[:asset['table_offset']]+b'X'+image[asset['table_offset']+1:]
    with pytest.raises(AssetError, match='failed sample validation'):
        libmus_song.preview(broken, asset, dict(sample=0))


# Arithmetic-coded literals produced from the homemade control graph.
_PACKED_CONTROL = bytes.fromhex(
        '000000f4c0437af8c1cfa2dfb61d888b4cf1859b3bc457ffe74b65f4074794a97b'
        '3fffffff89c5fc8de7f0bd2f9a177d6d17dde0bfffffffdb713fffd8385fc67ff'
        'fffffffffffffffffff8e3c9188ffff862dffcbd3e973ffffffffffffffffffff'
        'ffffffffffffffb757fb80b633fc0000')


@pytest.mark.parametrize('order', ['big','little'])
def test_lzari_controls_use_the_decoded_predictor_books(order):
    from decompassets.n64 import lzari

    packed = _PACKED_CONTROL if order == 'big' else _PACKED_CONTROL[:4][::-1]+_PACKED_CONTROL[4:]
    raw, consumed = lzari.unpack(packed,order=order)
    assert raw == fixture()[64:308] and consumed == len(packed)
    image = bytes(32)+packed+fixture()[320:]
    bank, first, second = ptr_audio.regions(image)
    assert bank['compressed_control'] == (32, len(packed))
    assert bank['control_byte_order'] == order
    assert bank['table_offset'] == 32+len(packed)
    for row, options in ((bank, {'sample':1}), (first, {}), (second, {})):
        assert any(wav(ptr_audio.preview(image,row,options))[2])
    with pytest.raises(lzari.LzariError, match='Truncated'):
        lzari.unpack(packed[:-5],order=order)
    with pytest.raises(lzari.LzariError, match='size'):
        lzari.unpack(packed,order=order,limit=len(raw)-1)


# Synthetic binary header, master tempo and two note tracks.
_PACKED_SONG = bytes.fromhex(
    '00000067fffffb9d19ffff7e7fff37afe53effa100fdb417e8cfbf9fa3d4d8feccb'
    '7ffffffffffffc09ce399bffffffffffe35dfe51a3462b5126d2778240d4de41cf9acf2a00000')


def test_binary_lzari_song_maps_instruments_and_renders_with_its_adjacent_bank():
    from decompassets import n64

    song = _PACKED_SONG
    image = bytes(32)+bytes.fromhex('00000001')+song+_PACKED_CONTROL+fixture()[320:]
    asset, = [row for row in n64.regions(image) if row.get('layout') == 'libmus-binary-song']
    assert asset['channels'] == 2 and asset['notes'] == 3
    assert asset['control'] == 36+len(song)
    rendered = n64.preview(image, asset, {'sample':0})
    assert rendered['details']['mixed_notes'] == 2
    assert any(wav(rendered)[2])
    detached = image[:asset['control']]+bytes(36)+image[asset['control']:]
    assert not any(row.get('layout') == 'libmus-binary-song' for row in n64.regions(detached))


def test_binary_effects_validate_the_track_directory_and_map_wave_ids():
    from decompassets.n64 import libmus_song

    track = bytes.fromhex('81 00 30 18 80')
    raw = struct.pack('>8I', 1,1,1,0,0,32+len(track),32,100)+track+struct.pack('>H',4)
    scores = libmus_song.binary_effects(raw,{4})
    assert [(note.wave,note.key,note.duration) for note in scores[0]['notes']] == [(4,48,24)]
    assert libmus_song.binary_effects(raw,{0}) is None
    assert libmus_song.binary_effects(raw[:-1],{4}) is None


def test_uncompressed_binary_song_follows_a_little_endian_bank_wave_table():
    from decompassets import n64
    from decompassets.n64 import lzari

    bank = _PACKED_CONTROL[:4][::-1]+_PACKED_CONTROL[4:]
    song, _ = lzari.unpack(_PACKED_SONG)
    image = bytes(32)+bank+fixture()[320:]
    image += bytes(-len(image)%8)+song
    asset, = [row for row in n64.regions(image) if row.get('layout') == 'libmus-binary-song']
    assert asset['control_byte_order'] == 'little' and not asset['sequence_packed']
    assert any(wav(n64.preview(image,asset,{'sample':0}))[2])


def test_binary_effect_count_is_independent_of_the_wave_lookup_count():
    from decompassets.n64 import libmus_song

    first = bytes.fromhex('81 00 30 18 80')
    second = bytes.fromhex('81 00 31 18 80')
    header = struct.pack('>10I',2,1,1,0,0,40+len(first)+len(second),40,100,40+len(first),100)
    raw = header+first+second+struct.pack('>H',4)
    assert [score['notes'][0].key for score in libmus_song.binary_effects(raw,{4})] == [48,49]


def test_lzari_rescales_symbol_frequencies_in_long_streams():
    from decompassets.n64 import lzari

    # Synthetic literal-only stream with varied symbols after the first rescale.
    encoded = bytes.fromhex(
        'e37f0000cb017fffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'ffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffffff'
        'fffffffffffffffffffffffffffffffffffffd61d425809562fe1564aa24d1347a5c9d15b859'
        'f9ad1f325cae9c3660d940fb1a8b1a5e7b3771b1cea2fb452574e364a5e612afc867ad925fc0'
        '00000000'
    )
    decoded, consumed = lzari.unpack(encoded, order='little')
    assert decoded == b'A'*32700+b'BCD'*13
    assert 4 < consumed <= len(encoded)


def test_aligned_wave_control_and_raw_sequences_resolve_a_local_pair():
    from decompassets.n64 import libmus_song, lzari

    control = fixture()[64:308]
    table = fixture()[320:]
    pad = bytes(8+(-len(table)%8))
    # Both tables validate structurally. Only the second has the exact local
    # terminator and alignment before the control graph.
    image = table+bytes((-len(table))%8)+table+pad+control
    bank, *_ = ptr_audio.regions(image)
    assert bank['table_offset'] == len(table)+(-len(table)%8)
    assert bank['table_confidence'] == 'adjacent wave and control pair'
    assert any(wav(ptr_audio.preview(image,bank,{'sample':1}))[2])

    aligned = image+bytes(8+(-len(image)%8))
    music, _ = lzari.unpack(_PACKED_SONG)
    track = bytes.fromhex('81 00 00 18 80')
    effects = struct.pack('>8I',1,1,2,0,0,32+len(track),32,100)+track+bytes(4)
    for sequence, layout in ((music,'libmus-binary-song'),(effects,'libmus-binary-effects')):
        source = aligned+sequence
        asset, = libmus_song.regions(source,ptr_audio.regions(source))
        assert asset['layout'] == layout
        assert any(wav(libmus_song.preview(source,asset,{'sample':0}))[2])


def test_rnc_controls_pair_with_aligned_song_effects_and_marked_waves():
    from decompassets import n64
    from decompassets.n64 import lzari

    from .test_rnc import literal_block

    def aligned(data):
        return data + bytes((-len(data))%8)

    track = bytes.fromhex('81 00 30 18 80')
    effects = struct.pack('>8I', 1,1,1,0,0,32+len(track),32,100)+track+struct.pack('>H',1)
    song, _ = lzari.unpack(_PACKED_SONG)
    controls = fixture()[64:308]
    first = aligned(literal_block(effects))
    control = aligned(literal_block(controls))
    second = aligned(literal_block(song))
    image = first + control + second + fixture()[320:]
    rows = n64.regions(image)
    bank, = [a for a in rows if a.get('bank_offset') == len(first) and a['offset'] == len(first)]
    assert bank['control_codec'] == 'rnc'
    assert bank['table_offset'] == len(first)+len(control)+len(second)
    assert len(bank['samples']) == 2
    assert any(wav(n64.preview(image,bank,dict(sample=1)))[2])
    sequences = {a['kind']:a for a in rows if a.get('sequence_codec') == 'rnc'}
    assert set(sequences) == {'audio sequence', 'music sequence'}
    assert all(any(wav(n64.preview(image,a,dict(sample=0)))[2]) for a in sequences.values())
    bad = bytearray(image)
    bad[len(first)+14] ^= 1  # packed control CRC
    assert not any(a.get('control_codec') == 'rnc' for a in n64.regions(bad))


def test_split_raw_sequences_pair_music_and_effects_with_their_wave_banks():
    from decompassets.n64 import libmus_song, lzari

    song, _ = lzari.unpack(_PACKED_SONG)
    track = bytes.fromhex('81 00 30 18 80')
    effect = struct.pack('>8I', 1, 1, 1, 0, 0, 32 + len(track), 32, 100) + track + struct.pack('>H', 4)
    image = bytearray(768)
    image[192:192 + len(effect)] = effect
    image[192 + len(effect)] = 1
    image[448:448 + len(song)] = song
    image[576:576 + len(song)] = song
    music = dict(offset=128, size=32, table_offset=64, samples=[{'instrument': 0}, {'instrument': 1}])
    effects = dict(offset=384, size=48, table_offset=256, samples=[{'instrument': 4}])

    assets = libmus_song._split_raw_sequences(image, [music, effects], lambda: None)
    assert [(asset['offset'], asset['control'], asset['table_offset']) for asset in assets] == [
        (192, 384, 256), (448, 128, 64), (576, 128, 64),
    ]
    assert assets[0]['layout'] == 'libmus-binary-effects'

    ambiguous = dict(effects, samples=[*effects['samples'], *music['samples']])
    assert not libmus_song._split_raw_sequences(image, [music, ambiguous], lambda: None)
    assert not libmus_song._split_raw_sequences(image, [music, dict(effects, table_offset=320)], lambda: None)


def test_contiguous_raw_songs_use_the_unique_wave_bank():
    from decompassets.n64 import libmus_song, lzari

    song, _ = lzari.unpack(_PACKED_SONG)
    image = bytearray(fixture(pcm=True,loop=True) + bytes(64))
    if len(image)%2:
        image.append(0)
    offsets = []
    for _ in range(3):
        offsets.append(len(image))
        image.extend(song)
        if len(image)%2:
            image.append(0x7f)  # the original alignment byte need not be zero
    banks = [bank for bank in ptr_audio.regions(image) if bank.get('samples')]
    rows = libmus_song._contiguous_raw_songs(image,banks,lambda:None)
    assert [row['offset'] for row in rows]==offsets
    assert all(any(wav(libmus_song.preview(image,row,{'sample':0}))[2]) for row in rows)
    assert not libmus_song._contiguous_raw_songs(image,[banks[0],dict(banks[0],offset=999)],lambda:None)
    broken=bytearray(image)
    broken[offsets[1]+4:offsets[1]+8]=bytes(4)
    assert not libmus_song._contiguous_raw_songs(broken,banks,lambda:None)


def test_sixteen_byte_aligned_binary_song_run():
    from decompassets.n64 import libmus_song, lzari

    song, _ = lzari.unpack(_PACKED_SONG)
    image = bytearray(fixture(pcm=True, loop=True) + bytes(64))
    image.extend(bytes((-len(image)) % 16))
    offsets = []
    for _ in range(3):
        offsets.append(len(image))
        image.extend(song)
        image.extend(b'\x7f' * ((-len(image)) % 16))
    banks = [bank for bank in ptr_audio.regions(image) if bank.get('samples')]
    rows = libmus_song._contiguous_raw_songs(image, banks, lambda: None)
    assert [row['offset'] for row in rows] == offsets
    assert any(wav(libmus_song.preview(image, rows[0], {'sample': 0}))[2])


def test_versioned_raw_effects_allow_large_valid_directories():
    from decompassets.n64 import libmus_song

    count = 300
    track = bytes.fromhex('81 00 30 20 80')
    start = 24+count*8
    lookup = start+len(track)*count
    header = struct.pack('>6I', count, count, 1, 0, 0, lookup)
    table = b''.join(struct.pack('>2I', start+len(track)*i, 100) for i in range(count))
    raw = header+table+track*count+struct.pack('>H', 4)
    bank = dict(offset=0, size=16, table_offset=0, samples=[{'instrument': 4}])
    prefix = bytes.fromhex('000000000000000200000004')
    image = bytes(16)+prefix+raw
    asset = libmus_song._versioned_effects(image, bank)
    assert len(asset['samples']) == count
    assert asset['size'] == len(raw)
    assert libmus_song._versioned_effects(bytes(28)+raw, bank) is None
    assert libmus_song._versioned_effects(image[:-1], bank) is None


def test_named_effect_directory_may_have_an_empty_slot():
    from decompassets.n64 import libmus_song

    empty = b'\x80'
    track = bytes.fromhex('81 00 30 18 80')
    header = struct.pack('>10I', 2, 1, 1, 0, 0, 40+len(empty)+len(track), 40, 100, 41, 100)
    raw = header+empty+track+struct.pack('>H', 4)
    assert libmus_song.binary_effects(raw, {4}) is None
    scores = libmus_song.binary_effects(raw, {4}, allow_empty=True)
    assert not scores[0]['notes'] and scores[1]['notes'][0].wave == 4
    assert libmus_song.binary_effects(raw, {3}, allow_empty=True) is None


def test_preceding_waves_with_only_alignment_resolve_a_local_pair():
    control = fixture()[64:308]
    table = fixture()[320:]
    image = table + bytes(-len(table) % 8) + control + bytes(16) + table
    bank, *_ = ptr_audio.regions(image)
    assert bank['table_offset'] == 0
    assert bank['table_confidence'] == 'adjacent wave and control pair'
    assert any(wav(ptr_audio.preview(image, bank, {'sample': 1}))[2])
    # A nonzero byte in the alignment is not evidence of an adjacent pair.
    broken = bytearray(image)
    broken[len(table)] = 1
    bank, *_ = ptr_audio.regions(bytes(broken))
    assert bank['table_confidence'] == 'identical candidate samples; placement unresolved'


def test_identical_candidate_samples_play_without_claiming_the_table_location():
    image = fixture()
    table = image[320:]
    ambiguous = image[:320] + bytes(16) + table + bytes(16) + table
    bank, *_ = ptr_audio.regions(ambiguous)
    assert bank['table_confidence'] == 'identical candidate samples; placement unresolved'
    assert len(bank['table_candidates']) == 2
    assert any(wav(ptr_audio.preview(ambiguous, bank, {}))[2])
    # A different valid sample leaves the placement and playback unresolved.
    changed = bytearray(ambiguous)
    changed[-1] ^= 1
    bank, *_ = ptr_audio.regions(bytes(changed))
    assert bank['table_confidence'] == 'unresolved'
    with pytest.raises(AssetError, match='no uniquely fitting'):
        ptr_audio.preview(bytes(changed), bank, {})


def test_a_wave_table_with_no_pointer_bank_runs_to_the_next_header():
    image = ptr_audio.WAVES+b'\x11'*100+bytes(12)+ptr_audio.WAVES+b'\x22'*8
    first, = ptr_audio.regions(image)
    assert (first['offset'], first['size'], first['confidence']) == (0, 120, 'tentative')
    assert not first['samples']


def test_last_wave_table_ends_at_the_next_intact_packed_file():
    from tests.test_rnc import literal_block
    packed = literal_block(b'packed bank controls')
    table = ptr_audio.WAVES + bytes(range(1, 241))
    image = bytes(64) + table + packed
    rows = ptr_audio.regions(image)
    assert [(row['offset'], row['size']) for row in rows] == [(64, len(table))]
    # A magic that unpacks to nothing sound is no boundary, so the table's end stays unknown.
    assert ptr_audio.regions(bytes(64) + table + b'RNC\x01' + bytes(32)) == []


def test_an_uncompressed_effects_directory_after_the_waves_is_bounded():
    from decompassets.n64 import libmus_song

    image = fixture()
    bank, = [row for row in ptr_audio.regions(image) if row['samples'] and row['offset'] == row['bank_offset']]
    end = max(sample['offset']+sample['size'] for sample in bank['samples'])
    wave = bank['samples'][0]['instrument']
    track = bytes.fromhex('81 00 30 18 80')
    effects = struct.pack('>8I', 1,1,1,0,0,32+len(track),32,100)+track+struct.pack('>H', wave)
    start = (end+15)&~15
    image += bytes(start-len(image))+effects+b'unrelated'
    found, = [row for row in libmus_song.regions(image, [bank]) if row['layout'] == 'libmus-binary-effects']
    assert (found['offset'], found['size']) == (start, len(effects))
    broken = bytearray(image)
    broken[start+len(effects)-1] ^= 0x7f  # the lookup now names no wave of this bank
    assert not [row for row in libmus_song.regions(bytes(broken), [bank])
                if row['layout'] == 'libmus-binary-effects']


def test_a_studio_tagged_wave_table_ends_at_the_next_sized_lzss_stream():
    table = b'Abc WaveTables \0' + bytes(range(1, 241))
    # Four literals: the stream states sixteen bytes and a flag byte heads each eight.
    stream = b'LZSS' + (16).to_bytes(4, 'little') + (b'\xff' + b'abcdefgh') * 2
    rows = ptr_audio.regions(bytes(64) + table + stream)
    assert [(row['offset'], row['size'], row['label']) for row in rows] == [(64, len(table), 'libmus wave table')]
    assert ptr_audio.regions(bytes(64) + table + b'LZSS' + bytes(32)) == []


def test_a_versioned_effect_bank_ends_at_its_last_streams_terminator():
    streams = [b'\x95\xff\x10\x20\x96', b'\x10\x20\x80', b'\x11\x20\x80', b'\x12\x20\x80']
    count, table_end = len(streams), 0x38+8*len(streams)
    offsets = [table_end+sum(map(len, streams[:i])) for i in range(count)]
    bank = bytearray(0x38)
    bank[:20] = struct.pack('>5I', 0x215, count, 3, 0x38, 0x38+4*count)
    bank += struct.pack(f'>{count}I', *offsets) + bytes(4*count) + b''.join(streams)
    image = bytes(64) + bytes(bank) + bytes(64)
    row, = ptr_audio.regions(image)
    assert (row['offset'], row['size'], row['confidence']) == (64, len(bank), 'validated')
    broken = bytearray(image)
    broken[64+offsets[2]-1] = 0
    assert ptr_audio.regions(bytes(broken)) == []


def test_waves_no_bank_refers_to_stay_part_of_a_table_that_ends_at_a_header():
    # The control graph comes after its own table here, with more waves between them than the bank lists.
    image = fixture()
    control, table = image[64:320], image[320:]
    data = bytes(64)+table+bytes(-len(table) % 16)+b'\x11'*256+control
    rows = ptr_audio.regions(data)
    spare = [r for r in rows if r['label'] == 'libmus waves no bank refers to']
    bank_start = data.index(ptr_audio.MAGIC)
    assert spare and spare[-1]['offset']+spare[-1]['size'] == bank_start
    assert all(r['confidence'] == 'tentative' for r in spare)
