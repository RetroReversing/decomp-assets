import struct

import pytest

from decompassets.n64 import audio, dean_codec, iguana_archive, iguana_audio, preview, regions

from .test_compact_midi import _sequence
from .test_dean_codec import _image
from .test_native_audio import fixture, wav
from .test_rnc import literal_block


def aligned(data):
    return data+bytes(-len(data)%4)


def archive(members):
    return b''.join(struct.pack('>I',len(data))+aligned(name+b'\0') for name,data in members)+bytes.fromhex(
        'ffffffff6d616b65')+b''.join(data for _,data in members)


def test_paired_music_and_relocated_waves_from_validated_iguana_directory():
    image,_,base=fixture()
    controls=bytearray(image[128:base])
    for field in (4,44,80,84,128,132,136,144,148,152,272,296):
        value, = struct.unpack_from('>I',controls,field)
        struct.pack_into('>I',controls,field,0x202000+value)
    for flag in (34,67,142,158,265,289):
        controls[flag]=1
    song=aligned(_sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f')))
    group=struct.pack('>III',1,12,len(song)+12)+song
    sound=struct.pack('>4I',2,16,20,20+len(group))+bytes(4)+group
    rom=archive([(b'CODE.BIN',aligned(literal_block(b'code'))),(b'data/sound/sfx.fsd',sound),
                 (b'data/sound/music.ctl',controls),(b'data/sound/music.tbl',image[base:])])
    directory,=iguana_archive.directories(rom)
    assert len(directory)==4
    bank,sequence=iguana_audio.regions(rom)
    assert bank['relocation']==0x202000 and len(bank['samples'])==2
    assert wav(audio.preview(rom,bank,{'sample':1}))[0]==22050
    result=preview(rom,sequence,{'sample':0})
    assert result['details']['channels']==2 and result['details']['mixed_notes']==1
    assert not iguana_audio.regions(rom[:-1])


def test_iguana_dean_directory_keeps_original_rate_and_requires_exact_extents():
    codebooks=_image(padding=16)
    payload=bytes(12)+b'\x80\0'+bytes(2)
    clip=aligned(struct.pack('>III',9450,2,len(payload))+payload)
    directory=struct.pack('>III',2,12,12+len(clip))+clip*2
    image=aligned(codebooks)+directory
    table=dean_codec.table_offset(image)
    assert table==0
    start=len(aligned(codebooks))
    first,second=iguana_audio._dean_rows(image,start,len(image),table,lambda:None)
    for item in (first,second):
        rate, samples=wav(preview(image,item,{}))
        assert rate==9450 and len(samples)==256 and any(samples)
    assert not iguana_audio._dean_rows(image,start,len(image)-1,table,lambda:None)
    rom=archive([(b'CODE.BIN',aligned(literal_block(b'code'))),(b'data/sound/pbpsfx.bin',directory),
                 (b'extra.bin',b'data'),(b'books.bin',aligned(codebooks))])
    reported=[asset for asset in regions(rom) if asset.get('layout')=='iguana-dean']
    assert len(reported)==2 and all(asset['table_offset'] for asset in reported)


def test_packed_directory_recovers_codebooks_from_verified_program_output():
    code = _image(padding=16,bias=0x100000)
    program = bytearray(aligned(literal_block(code)))
    program[14] ^= 0xff  # The output CRC survives an outdated packed CRC.
    payload = bytes.fromhex('00000000000000000000000080000000')
    clip = struct.pack('>III',9450,2,len(payload))+payload
    table = struct.pack('>III',2,12,12+len(clip))+clip*2
    members = [(b'CODE.BIN',program),(b'data/sound/pbpsfx.bin',table),(b'duplicate.bin',b'123'),
               (b'duplicate.bin',b'45')]
    directory = b''.join(struct.pack('>I',len(data))+name+bytes(1) for name,data in members)
    image = directory+bytes.fromhex('ffffffff')+b''.join(data for _,data in members)
    first, second = iguana_audio.regions(image)
    assert first['dean_program']==(len(directory)+4,len(directory)+4+len(program))
    assert all(wav(preview(image, item, {}))[0]==9450 for item in (first,second))
    invalid = bytearray(image)
    invalid[first['dean_program'][0]+12] ^= 0xff
    assert all(not item['samples'][0]['preview_available'] for item in iguana_audio.regions(invalid))


def test_packed_names_allow_aligned_payload_and_unpadded_last_clip():
    code = aligned(literal_block(_image(padding=16,bias=0x100000)))
    payload = bytes.fromhex('00000000000000000000000080000000')+bytes(1)
    clip = struct.pack('>III',9450,2,len(payload))+payload
    samples = struct.pack('>III',2,12,12+len(aligned(clip)))+aligned(clip)+clip
    members = [(b'CODE.BIN',code),(b'data/sound/pbpsfx.bin',samples),(b'extra.bin',b'abcd'),
               (b'extra22.bin',b'xyz')]
    directory = b''.join(struct.pack('>I',len(data))+name+bytes(1) for name,data in members)
    prefix = directory+bytes.fromhex('ffffffff')
    assert len(prefix)%4
    image = aligned(prefix)+b''.join(data for _,data in members)
    assets = iguana_audio.regions(image)
    assert len(assets)==2
    assert all(wav(preview(image, asset, {}))[0]==9450 for asset in assets)


def test_chunked_control_banks_pair_with_named_waves_and_check_samples():
    from .test_packed_filesystems import chunked

    image, _, base = fixture()
    controls = image[128:base]
    rom = archive([(b'CODE.BIN', aligned(literal_block(b'code'))),
                   (b'data/sound/music.ctl', aligned(chunked(controls))),
                   (b'data/sound/music.tbl', image[base:]), (b'extra.bin', b'1234')])
    rom = rom.replace(bytes.fromhex('ffffffff6d616b65'), bytes.fromhex('ffffffff00000000'), 1)
    directory, = iguana_archive.directories(rom)
    assert directory[b'data/sound/music.ctl'][0] < directory[b'data/sound/music.tbl'][0]
    bank, = iguana_audio.regions(rom)
    assert bank['layout'] == 'iguana-chunked-bank' and len(bank['samples']) == 2
    assert wav(preview(rom, bank, {'sample': 1}))[0] == 22050
    damaged = bytearray(rom)
    damaged[bank['samples'][0]['offset']] = 15
    partial, = iguana_audio.regions(damaged)
    assert len(partial['samples']) == 1 and partial['unsupported_samples'] == 1
    damaged[bank['offset']+18] = 0
    assert not iguana_audio.regions(damaged)


def test_chunked_sequences_use_decompressed_controls_and_wave_bank():
    from .test_packed_filesystems import chunked

    image, _, base = fixture()
    song = aligned(_sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f')))
    group = struct.pack('>III', 1, 12, len(song)+12)+song
    sound = struct.pack('>4I', 2, 16, 20, 20+len(group))+bytes(4)+group
    rom = archive([(b'CODE.BIN', aligned(literal_block(b'code'))),
                   (b'data/sound/score.fsd', aligned(chunked(sound))),
                   (b'data/sound/music.ctl', aligned(chunked(image[128:base]))),
                   (b'data/sound/music.tbl', image[base:])])
    rom = rom.replace(bytes.fromhex('ffffffff6d616b65'), bytes.fromhex('ffffffff00000000'), 1)
    bank, sequence = iguana_audio.regions(rom)
    assert bank['layout'] == 'iguana-chunked-bank'
    assert sequence['layout'] == 'iguana-chunked-midi' and len(sequence['samples']) == 1
    result = preview(rom, sequence, {'sample': 0})
    assert result['details']['channels'] == 2 and result['details']['mixed_notes'] == 1
    assert any(wav(result)[1])


def test_chunked_program_directory_pairs_wrapped_control_and_sequences():
    from .test_packed_filesystems import chunked

    image, _, base = fixture()
    controls = bytearray(image[128:base])
    for field in (4, 44, 80, 84, 128, 132, 136, 144, 148, 152, 272, 296):
        value, = struct.unpack_from('>I', controls, field)
        struct.pack_into('>I', controls, field, 0x202014+value)
    for flag in (34, 67, 142, 158, 265, 289):
        controls[flag] = 1
    song = aligned(_sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f')))
    group = struct.pack('>III', 1, 12, len(song)+12)+song
    sound = struct.pack('>4I', 2, 16, 20, 20+len(group))+bytes(4)+group
    members = [(b'bin/example/ingame.bin', aligned(chunked(b'program'))),
               (b'data/sound/score.fsd', sound),
               (b'data/sound/music.ctl', bytes(20)+controls),
               (b'data/sound/music.tbl', image[base:])]
    rom = archive(members).replace(bytes.fromhex('ffffffff6d616b65'), bytes.fromhex('ffffffff'), 1)
    directory, = iguana_archive.directories(rom)
    bank, sequence = iguana_audio.regions(rom)
    assert bank['offset'] == directory[b'data/sound/music.ctl'][0]+20
    assert sequence['layout'] == 'iguana-compact-midi'
    assert wav(preview(rom, sequence, {}))[0] == 22050
    damaged = bytearray(rom)
    at = directory[b'bin/example/ingame.bin'][0]+18
    damaged[at:at+2] = bytes(2)
    assert not list(iguana_archive.directories(damaged))


def test_partial_control_keeps_only_validated_sample_frames(monkeypatch):
    image = bytearray(0x5000)
    control, end, wave = 0x100, 0x3100, 0x4000
    struct.pack_into('>I', image, control+4, 0x202020)
    samples = [dict(relative_offset=i*9, size=9, encoded_size=9, codec='N64 VADPCM', predictors=1)
               for i in range(9)]
    image[wave+8*9] = 0x0f

    def bank(image, offset, *, relocation_base, **kwargs):
        if relocation_base != 0x202000:
            raise audio.BankError('wrong relocation')
        return dict(offset=offset, size=32, samples=samples)

    monkeypatch.setattr(audio, 'bank', bank)
    relocation, _, found = iguana_audio._partial_bank(image, control, control, end, wave, len(image), lambda: None)
    assert relocation == 0x202000 and len(found) == 8
    image[wave+7*9] = 0x0f
    assert iguana_audio._partial_bank(image, control, control, end, wave, len(image), lambda: None) is None


def test_mixed_bank_validates_dean_frame_and_previews_checked_program(monkeypatch):
    import hashlib

    from decompassets import formats

    program = _image(padding=8, bias=0x100000)
    packed = literal_block(program)
    image = bytearray(0x5000)
    control, end, wave = 0x100, 0x3100, 0x4000
    struct.pack_into('>I', image, control+4, 0x202020)
    samples = [dict(relative_offset=i*9, size=9, encoded_size=9, codec='N64 VADPCM', predictors=1)
               for i in range(8)]
    payload = bytes(12)+b'\x80\0'+bytes(2)
    image[wave+80:wave+80+len(payload)] = payload
    samples.append(dict(relative_offset=80, size=len(payload), codec='Acclaim DEAN', rate=11025,
                        dean_codebooks=0, dean_frames=2, samples=128))

    def bank(image, offset, *, relocation_base, **kwargs):
        if relocation_base != 0x202000:
            raise audio.BankError('wrong relocation')
        return dict(offset=offset, size=32, samples=samples)

    monkeypatch.setattr(audio, 'bank', bank)
    _, books = dean_codec._tables(program, 0, linked_program=True)
    dean = dict(anchor=0, books=books)
    _, _, found = iguana_audio._partial_bank(image, control, control, end, wave, len(image), lambda: None, dean)
    assert len(found) == 9 and found[-1]['codec'] == 'Acclaim DEAN'
    samples[-1]['size'] = 4
    assert len(iguana_audio._partial_bank(image, control, control, end, wave, len(image), lambda: None, dean)[2]) == 8
    image.extend(packed)
    asset = dict(layout='iguana-mixed-bank', offset=control, samples=found,
                 dean_program=0x5000, dean_program_size=len(packed),
                 dean_program_digest=hashlib.sha256(program).hexdigest(),
                 preview_settings=dict(source='rom', format='auto', offset=control))
    result = preview(image, asset, {'sample': 8})
    assert result['details']['format'] == 'Acclaim DEAN' and any(wav(result)[1])
    asset['dean_program_digest'] = 'changed'
    with pytest.raises(formats.AssetError, match='codebooks changed'):
        preview(image, asset, {'sample': 8})


def test_dean_program_requires_checked_compressed_codebooks():
    program = _image(padding=8, bias=0x100000)
    packed = literal_block(program)
    image = b'data'+packed
    found = iguana_audio._dean_program(image, {b'last': (0, 4)}, lambda: None)
    assert found['offset'] == 4 and found['anchor'] == 0
    damaged = bytearray(image)
    damaged[4+12] ^= 1
    assert iguana_audio._dean_program(damaged, {b'last': (0, 4)}, lambda: None) is None


def test_frontend_archive_pairs_named_music_only_when_one_bank_covers_it(monkeypatch):
    image, _, base = fixture()
    controls = bytearray(image[128:base])
    for field in (4,44,80,84,128,132,136,144,148,152,272,296):
        value, = struct.unpack_from('>I', controls, field)
        struct.pack_into('>I', controls, field, 0x202000+value)
    for flag in (34,67,142,158,265,289):
        controls[flag] = 1
    song = aligned(_sequence(bytes.fromhex('00 90 3c 60 18 00 ff 2f')))
    group = struct.pack('>III', 1, 12, len(song)+12)+song
    sound = struct.pack('>4I', 2, 16, 20, 20+len(group))+bytes(4)+group
    members = [(b'bin/frontend.bin', aligned(literal_block(b'frontend'))),
               (b'bin/ingame.bin', aligned(literal_block(b'ingame'))),
               (b'sound/music.tbj', aligned(image[base:])),
               (b'sound/music.ctj', aligned(controls)), (b'sound/sfx.fsd', sound)]
    header = b''.join(struct.pack('>I', len(data))+name+b'\0' for name,data in members)+bytes.fromhex('ffffffff')
    rom = aligned(header)+b''.join(data for _,data in members)
    directory, = iguana_archive.directories(rom)
    assert len(directory) == len(members)
    assets = iguana_audio.regions(rom)
    bank, = [item for item in assets if item['kind'] == 'audio']
    sequence, = [item for item in assets if item['kind'] == 'music sequence']
    assert sequence['confidence'] == 'inferred' and 'not established' in sequence['reason']
    result = preview(rom, sequence, {'sample': 0})
    assert wav(result)[0] == 22050 and 'bank is inferred' in result['details']['note']
    names = {b'sound/music.tbj': b'audio/music.tbl', b'sound/music.ctj': b'audio/music.ctl',
             b'sound/sfx.fsd': b'audio/sfx.fsd'}
    alternate = [(names.get(name, name), data) for name, data in members]
    alt_header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in alternate)
    alt_rom = aligned(alt_header + bytes.fromhex('ffffffff')) + b''.join(data for _, data in alternate)
    alt_sequence, = [item for item in iguana_audio.regions(alt_rom) if item['kind'] == 'music sequence']
    assert alt_sequence['confidence'] == 'inferred'
    assert wav(preview(alt_rom, alt_sequence, {'sample': 0}))[0] == 22050
    damaged = bytearray(rom); start,_ = directory[b'bin/ingame.bin'];damaged[start+12] ^= 1
    assert not list(iguana_archive.directories(damaged))
    monkeypatch.setattr(iguana_audio, '_banks', lambda *_args, **_kwargs: [bank, dict(bank)])
    assert not [item for item in iguana_audio.regions(rom) if item['kind'] == 'music sequence']


def test_frontend_directory_accepts_audio_pair_and_two_byte_members():
    frontend = literal_block(b'frontend')
    frontend += bytes(len(frontend) % 2)
    ingame = literal_block(b'ingame')
    ingame += bytes(len(ingame) % 2)
    members = [(b'bin/frontend.bin', frontend), (b'bin/ingame.bin', ingame),
               (b'audio/music.tbl', b'wave'), (b'audio/music.ctl', b'ctrl')]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in members)
    rom = header + bytes.fromhex('ffffffff') + b''.join(data for _, data in members)
    directory, = iguana_archive.directories(rom)
    assert len(directory) == len(members)
    assert not list(iguana_archive.directories(rom.replace(b'audio/music.tbl', b'other/music.tbl')))
    damaged = bytearray(rom)
    damaged[directory[b'bin/ingame.bin'][0] + 12] ^= 1
    assert not list(iguana_archive.directories(damaged))


def test_frontend_archive_exposes_named_dean_commentary():
    payload = bytes(12) + b'\x80\0' + bytes(2)
    clip = aligned(struct.pack('>III', 9450, 2, len(payload)) + payload)
    clips = struct.pack('>III', 2, 12, 12 + len(clip)) + clip * 2
    members = [(b'bin/frontend.bin', aligned(literal_block(b'frontend'))),
               (b'bin/ingame.bin', aligned(literal_block(b'ingame'))),
               (b'audio/music.tbl', b'wave'), (b'audio/music.ctl', b'ctrl'),
               (b'audio/pbpsfx.rax', clips), (b'books.bin', aligned(_image(padding=16)))]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in members)
    rom = aligned(header + bytes.fromhex('ffffffff')) + b''.join(data for _, data in members)
    assets = [item for item in iguana_audio.regions(rom) if item.get('layout') == 'iguana-dean']
    assert len(assets) == 2
    assert all(wav(preview(rom, item, {}))[0] == 9450 for item in assets)


def test_frontend_commentary_uses_unique_checked_trailing_program():
    payload = bytes(12) + b'\x80\0' + bytes(2)
    clip = aligned(struct.pack('>III', 9450, 2, len(payload)) + payload)
    clips = struct.pack('>III', 2, 12, 12 + len(clip)) + clip * 2
    members = [(b'bin/frontend.bin', aligned(literal_block(b'frontend'))),
               (b'bin/ingame.bin', aligned(literal_block(b'ingame'))),
               (b'audio/music.tbl', b'wave'), (b'audio/music.ctl', b'ctrl'),
               (b'audio/pbpsfx.rax', clips)]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in members)
    archive = aligned(header + bytes.fromhex('ffffffff')) + b''.join(data for _, data in members)
    archive = aligned(archive)
    program = _image(padding=8, bias=0x100000)
    packed = bytearray(literal_block(program))
    packed[14] ^= 1  # A stale packed checksum is safe only if the output checksum still verifies.
    image = archive + bytes(64) + packed
    clips = [item for item in iguana_audio.regions(image) if item.get('layout') == 'iguana-dean']
    assert len(clips) == 2 and all(item['samples'][0]['preview_available'] for item in clips)
    assert wav(preview(image, clips[0], {}))[0] == 9450

    corrupt = bytearray(image)
    corrupt[len(archive)+64+12] ^= 1
    assert all(not item['samples'][0]['preview_available'] for item in iguana_audio.regions(corrupt)
               if item.get('layout') == 'iguana-dean')
    ambiguous = image + bytes(-len(image) % 4) + packed
    assert all(not item['samples'][0]['preview_available'] for item in iguana_audio.regions(ambiguous)
               if item.get('layout') == 'iguana-dean')
