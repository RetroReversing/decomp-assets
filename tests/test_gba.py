"""GBA recognisers on synthetic bytes."""
import struct

from decompassets import gba
from decompassets.gba import dpak, gax, lzw


def compress(data):
    """An `LZW.` stream of `data`, growing codes from 9 to 12 bits as the decoder expects."""
    codes, table, width = [(lzw.CLEAR, 9)], {}, 9
    word = b''
    for byte in data:
        longer = word+bytes((byte,))
        if not word or longer in table:
            word = longer
            continue
        codes.append((table.get(word, word[0]), width))
        new = lzw.END+1+len(table)
        if new < 4096:
            table[longer] = new
            # The decoder adds this entry one code later, so it widens then.
            if new >= 1 << width and width < 12:
                width += 1
        word = bytes((byte,))
    if word:
        codes.append((table.get(word, word[0]), width))
    codes.append((lzw.END, width))
    value = bits = 0
    for code, size in codes:
        value |= code << bits
        bits += size
    return b'LZW.'+struct.pack('<I', len(data))+value.to_bytes((bits+7) // 8, 'little')


def pad(data):
    return data+bytes(-len(data) % 4)


def picture(tiles=2, rows=2, words=2, packed=True):
    palette = pad(compress(struct.pack('<256H', *range(256))))
    pixels = pad(compress(bytes(range(16))*2*tiles))
    screen = struct.pack(f'<{rows*words*2}H', *(1 | 0x1000 for _ in range(rows*words*2)))
    screen = pad(compress(screen)) if packed else screen
    at = 16+len(palette)
    header = struct.pack('<4HIHH', tiles, 32, rows, words, at+len(pixels), at, 0x53)
    return header+palette+pixels+screen


def archive(*files):
    at = 16+16*len(files)
    rows = b''
    for data in files:
        rows += struct.pack('<4I', 4, at, len(data), 0)
        at += len(data)
    return b'DPAK'+struct.pack('<HH', len(files), 101)+bytes(8)+rows+b''.join(files)


def test_a_stream_decodes_to_its_stated_size_and_end():
    data = bytes(range(256))*20+b'abcabcabcabc'*100
    stream = compress(data)
    assert lzw.decode(stream+b'tail', 0) == (data, len(stream))


def test_a_stream_with_a_wrong_size_or_no_end_is_refused():
    stream = compress(b'hello hello hello')
    wrong = stream[:4]+struct.pack('<I', 99)+stream[8:]
    assert lzw.decode(wrong, 0) is None
    assert lzw.decode(stream[:-2], 0) is None
    assert lzw.decode(b'LZW.'+bytes(32), 0) is None


def test_an_archive_lists_its_files_and_the_pictures_among_them():
    for packed in (True, False):
        image = bytes(32)+archive(picture(packed=packed), b'other data!!')
        found = gba.regions(image)
        labels = [r['label'] for r in found]
        assert 'DPAK archive (2 files)' in labels
        assert [r['kind'] for r in found if r['layout'] in (dpak.PALETTE, dpak.TILES, dpak.MAP)] == [
            'palette', 'image', 'data']
        tiles = next(r for r in found if r['layout'] == dpak.TILES)
        assert (tiles['preview_settings']['width'], tiles['preview_settings']['height']) == (32, 16)
        preview = gba.preview(image, tiles, {})
        assert (preview['details']['width'], preview['details']['height']) == (32, 16)
        assert gba.preview(image, next(r for r in found if r['layout'] == dpak.PALETTE), {})['mime'] == 'image/png'
        assert not [r for r in found if r['layout'] == lzw.LAYOUT]


def test_an_archive_with_a_gap_is_refused():
    image = bytearray(archive(b'aaaa', b'bbbb'))
    struct.pack_into('<I', image, 16+16+4, 16+32+8)
    assert dpak.regions(bytes(image), {}) == []


def sound(banner=True):
    image = bytearray(b'GAX Sound Engine v2.01b' if banner else b'x'*23)
    image += bytes(-len(image) % 4)

    def bank():
        entries = []
        for n in range(8):
            entries.append((len(image), 6+n % 2))
            image.extend(bytes((n,))*(6+n % 2))
            image.extend(bytes(-len(image) % 4))
        for offset, size in entries:
            image.extend(struct.pack('<2I', gax.ROM_BASE+offset, size))
    bank()
    image.extend(b'"title" \xa9 A Composer\0')
    image.extend(bytes(-len(image) % 4))
    bank()
    return bytes(image)


def test_maps_sample_banks_and_the_songs_between_them():
    image = sound()
    found = gba.regions(image)
    assert sum(r['layout'] == gax.SAMPLE for r in found) == 16
    assert sum(r['layout'] == gax.TABLE for r in found) == 2
    songs = next(r for r in found if r['layout'] == gax.SONGS)
    assert songs['confidence'] == 'tentative' and '"title"' in songs['reason']
    sample = next(r for r in found if r['layout'] == gax.SAMPLE)
    assert sample['media'] == 'audio' and sample['samples'][0]['samples'] == sample['size']
    assert gba.preview(image, sample, {'rate': '8000'})['details']['rate'] == 8000


def test_no_sound_is_claimed_without_the_engine():
    assert gba.regions(sound(banner=False)) == []
