import struct

import pytest

from decompassets import n64, rnc
from decompassets.n64 import dean_audio, rnx, rnx_atlas, textures

from .test_rnc_textures import mixed_bank, sum_block


def page(data, tag):
    packed = tag + sum_block(data)[4:]
    return packed + bytes(-len(packed) % 8)


def test_rnx_blocks_follow_relative_alignment_and_verify_every_page():
    first = bytes(range(256)) * 64
    last = b'tail'
    stream = page(first, b'RNX\1') + page(last, b'RNC\1') + b'END!'
    whole = bytes(4) + stream
    assert rnx.unpack(whole, 4) == (first + last, len(stream))
    assert textures.decode(stream) == (first + last, rnx.CODEC)
    damaged = bytearray(stream)
    damaged[15] ^= 1
    for invalid in (damaged, stream[:-1]):
        with pytest.raises(rnc.RncError):
            rnx.unpack(invalid)
    with pytest.raises(rnc.RncError, match='output limit'):
        rnx.unpack(stream, max_output=len(first))


def test_rnx_recognizes_a_texture_bank_with_a_fill_tail():
    base = mixed_bank()
    # A larger second RGBA tile makes the bank span the first 16 KiB page.
    first = base[:16]
    second = struct.pack('>B3sBBBBII', 1, b'\xff' * 3, 64, 64, 6, 6, 288, 288)
    raw = first + second + base[32:288] + bytes(64 * 64 * 4)
    tail = struct.pack('>4sHBB', b'FILL', len(raw) - rnx.PAGE, 0, 0)
    stream = page(raw[:rnx.PAGE], b'RNX\1') + tail + b'END!'
    bank, = rnx.regions(stream)
    assert len(bank['textures']) == 2
    assert n64.preview(rnx.unpack(stream)[0], bank, {'texture': 1})['details']['width'] == 64


def test_atlas_checks_all_boundaries_and_previews_supported_direct_tiles():
    tile = struct.pack('>BBBH', 0,8,8,0) + bytes(32)
    data = (struct.pack('>I',30) + b'\xcd'*6 + struct.pack('>I',62)
            + struct.pack('>BBII',1,1,64,62+len(tile)) + b'\xcd'*6 + b'\xf8\x01'*16 + tile)
    items = rnx_atlas.layout(data)
    assert len(items) == 1
    assert rnx_atlas.preview(data, rnx_atlas.asset(items,0,len(data)), {})['details']['width'] == 8
    assert rnx_atlas.layout(data[:-1]) is None


def test_dean_requires_agreeing_directory_and_stream_metadata():
    stream = struct.pack('>III',11025,1,4) + b'\x01\x02\x03\x04'
    record = b'RAW!' + struct.pack('>I',len(stream)) + stream + b'END!'
    directory = b''.join(struct.pack('>III',24+i*len(record),len(stream),sum(stream)) for i in range(2))
    image = directory + 2*record
    first, second = dean_audio.regions(image)
    assert first['samples'][0]['preview_available'] is False
    assert n64.preview(image, second, {})['fields']['Sample rate (Hz)'] == 11025
    corrupt = bytearray(image)
    corrupt[-5] ^= 1
    assert not dean_audio.regions(corrupt)
    assert not dean_audio.regions(record)


def crc_page(data, tag):
    from .test_rnc import literal_block
    packed = tag + literal_block(data)[4:]
    return packed + bytes(-len(packed) % 8)


def test_rnx_chains_with_rnc_crcs_and_fill_pages_decode_whole():
    # An N64 game keeps RNC's two CRCs in each 16 KiB page and inserts FILL pages: the byte-sum
    # check rejected all 689 of its pages, leaving them for the per-page scan without their FILL or END!.
    first = bytes(range(256)) * 64
    last = b'tail'
    fill = b'FILL' + struct.pack('>HBB', rnx.PAGE, 0, 0)
    stream = crc_page(first, b'RNX\1') + fill + crc_page(last, b'RNC\1') + b'END!'
    assert rnx.unpack(stream) == (first + bytes(rnx.PAGE) + last, len(stream))
    asset, = rnx.regions(bytes(8) + stream)
    assert (asset['offset'], asset['size'], asset['decoded_size']) == (8, len(stream), len(first) + rnx.PAGE + 4)
    damaged = bytearray(stream)
    damaged[30] ^= 1
    with pytest.raises(rnc.RncError):
        rnx.unpack(damaged)


def test_one_rnx_chain_keeps_one_checksum():
    first = bytes(range(256)) * 64
    mixed = page(first, b'RNX\1') + crc_page(b'tail', b'RNC\1') + b'END!'
    with pytest.raises(rnc.RncError):
        rnx.unpack(mixed)


def test_rnx_chain_of_packed_code_keeps_its_expanded_copy():
    # A game's program is one RNX chain, expanded after the cartridge in the analysis image: fonts.py maps glyph
    # tables through that copy, so the chain stays a 'packed program image' like its pages were.
    code = (struct.pack('>II', 0x03E00008, 0x27BDFFE8) * 2048)[:rnx.PAGE]
    stream = crc_page(code, b'RNX\1') + crc_page(b'tail', b'RNC\1') + b'END!'
    image = stream + code + b'tail'
    asset, = rnx.regions(image)
    assert asset['resource_type'] == 'packed program image' and asset['kind'] == 'compressed'
    assert asset['resource_fields']['expanded_image_offset'] == len(stream)
    assert asset['compression']['expanded_bytes'] == len(code) + 4 and asset['size'] == len(stream)
    plain, = rnx.regions(stream)  # no expanded copy: an ordinary resource
    assert plain.get('resource_type') != 'packed program image'


def test_rnx_file_directories_verify_every_file_and_one_chunk_streams_keep_their_end(monkeypatch):
    first = bytes(range(256)) * 64
    lone = b'short file'
    chunk = page(lone, b'RNC\1')
    files = [page(first, b'RNX\1') + page(b'tail', b'RNC\1') + b'END!', chunk + b'END!']
    rows = []
    at = 2 * rnx.ROW.size
    for data, stored in ((first + b'tail', files[0]), (lone, files[1])):
        rows.append(rnx.ROW.pack(at, len(data), sum(data)))
        at += len(stored)
    image = bytes(16) + b''.join(rows) + b''.join(files) + bytes(8)
    directory, = rnx.directories(image)
    assert (directory['offset'], directory['size'], directory['kind']) == (16, 24, 'pointer table')
    assert [(e['offset'], e['decoded_size']) for e in directory['entries']] == [(40, len(first) + 4),
                                                                                (40 + len(files[0]), len(lone))]
    assert n64.preview(image, directory, {})['fields']['Files'] == 2
    # A wrong byte sum, or a file that doesn't end where the next starts, is not a directory.
    for bad in (rnx.ROW.pack(40 + len(files[0]), len(lone), sum(lone) + 1), rnx.ROW.pack(44 + len(files[0]), len(lone), sum(lone))):
        assert rnx.directories(bytes(16) + rows[0] + bad + b''.join(files) + bytes(8)) == []
    # Past the first files only the headers' sizes are read, and a wrong size still fails.
    monkeypatch.setattr(rnx, 'SUMMED_FILES', 1)
    assert len(rnx.directories(image)) == 1
    wrong_size = rnx.ROW.pack(40 + len(files[0]), len(lone) + 1, sum(lone))
    assert rnx.directories(bytes(16) + rows[0] + wrong_size + b''.join(files) + bytes(8)) == []
    # Another recogniser's asset that is exactly the lone chunk takes its padding and END!.
    exact = 18 + struct.unpack_from('>I', chunk, 8)[0]
    asset, = rnx.terminate(image, [dict(offset=40 + len(files[0]), size=exact)])
    assert asset['offset'] + asset['size'] == 16 + at
    unclosed = image[:16 + at - 4] + b'END?' + bytes(8)
    assert rnx.terminate(unclosed, [dict(offset=40 + len(files[0]), size=exact)])[0]['size'] == exact
