"""Sized-file directory and relocated audio controls, built from synthetic data."""
import struct

from decompassets.n64 import audio, sized_archive_audio

from .test_dean_codec import _image
from .test_native_audio import fixture, wav
from .test_rnc import literal_block


def _control(data, relocation):
    data = bytearray(data)
    for field in (4, 44, 80, 84, 128, 132, 136, 144, 148, 152, 272, 296):
        value, = struct.unpack_from('>I', data, field)
        struct.pack_into('>I', data, field, relocation + value)
    for flag in (34, 67, 142, 158, 265, 289):
        data[flag] = 1
    return data


def _banks(image):
    return [row for row in sized_archive_audio.regions(image) if row['kind'] == 'audio']


def _archive():
    image, _, table = fixture()
    bank = image[128:table]
    first = 0x800014
    second = first + len(bank)
    control = struct.pack('>5I', 2, first, 0, second, 0) + _control(bank, first) + _control(bank, second)
    files = [(b'first.dat', b'1234'), (b'second.dat', b'5678'),
             (b'~audio~\\Music.tbl', image[table:]), (b'~audio~\\Music.ctl', control)]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in files)
    return header + b'\xff' * 4 + b''.join(data for _, data in files)


def test_archive_audio_requires_directory_controls_and_sample_frames():
    image = _archive()
    banks = _banks(image)
    assert len(banks) == 2 and all(len(bank['samples']) == 2 for bank in banks)
    rate, samples = wav(audio.preview(image, banks[1], {'sample': 1}))
    assert rate == 22050 and any(samples)
    broken = bytearray(image)
    broken[banks[1]['samples'][1]['offset']] = 0x0f  # invalid predictor selector
    assert not _banks(broken)
    assert not _banks(image[:-1])


def test_archive_audio_accepts_forward_slash_audio_directory():
    image = _archive().replace(b'~audio~\\', b'audio/')
    banks = _banks(image)
    assert len(banks) == 2 and all(len(bank['samples']) == 2 for bank in banks)
    rate, samples = wav(audio.preview(image, banks[0], {'sample': 0}))
    assert rate == 22050 and any(samples)
    assert not _banks(image.replace(b'audio/Music.tbl', b'other/Music.tbl'))


def test_padded_frontend_directory_with_backslash_names_requires_checked_programs():
    image, _, table = fixture()
    bank = image[128:table]
    first = 0x800014
    second = first + len(bank)
    control = struct.pack('>5I', 2, first, 0, second, 0) + _control(bank, first) + _control(bank, second)
    def aligned(data):
        return data + bytes(-len(data) % 4)
    files = [(b'bin/frontend.bin', aligned(literal_block(b'frontend'))),
             (b'bin/ingame.bin', aligned(literal_block(b'ingame'))),
             (b'audio\\music.tbl', image[table:]), (b'audio\\music.ctl', control),
             (b'extra', b'data')]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in files) + b'\xff' * 4
    # Make the member boundary require two bytes of nonzero archive padding.
    if len(header) % 4 != 2:
        files[-1] = (files[-1][0] + b'x' * ((2-len(header)) % 4), files[-1][1])
        header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in files) + b'\xff' * 4
    assert len(header) % 4 == 2
    archive = header + b'\x12\x34' + b''.join(data for _, data in files)
    banks = _banks(archive)
    assert len(banks) == 2 and all(len(bank['samples']) == 2 for bank in banks)
    assert wav(audio.preview(archive, banks[0], {'sample': 0}))[0] == 22050
    damaged = bytearray(archive)
    damaged[len(header)+2+12] ^= 1
    assert not sized_archive_audio.regions(damaged)


def test_archive_dean_uses_exact_payload_size_from_its_marker():
    image, _, table = fixture()
    bank = bytearray(image[128:table])
    payload = bytes(12) + b'\x80\0' + bytes(4)
    struct.pack_into('>I', bank, 260, len(payload) - 2)
    struct.pack_into('>II4sIII', bank, 320, 1, 1, b'DEAN', 256, 2, len(payload))
    waves = bytearray(image[table:])
    waves[:len(payload)] = payload
    first = 0x800014
    second = first + len(bank)
    controls = struct.pack('>5I', 2, first, 0, second, 0) + _control(bank, first) + _control(bank, second)
    files = [(b'first.dat', b'1234'), (b'books.bin', _image(padding=8)),
             (b'~audio~\\Music.tbl', waves), (b'~audio~\\Music.ctl', controls)]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in files)
    archive = header + b'\xff' * 4 + b''.join(data for _, data in files)
    banks = _banks(archive)
    assert len(banks) == 2
    sample = banks[0]['samples'][0]
    assert sample['codec'] == 'Acclaim DEAN' and sample['size'] == len(payload)
    rate, samples = wav(audio.preview(archive, banks[0], {'sample': 0}))
    assert rate == 22050 and any(samples)
    damaged = bytearray(archive)
    marker = damaged.find(b'DEAN', banks[0]['offset'], banks[0]['offset'] + banks[0]['size'])
    damaged[marker:marker + 4] = b'FAKE'
    assert not any(bank['offset'] == banks[0]['offset'] and
                   any(sample['codec'] == 'Acclaim DEAN' for sample in bank['samples'])
                   for bank in _banks(damaged))


def _chunked(output, chunk_bytes=0x2000):
    """A chunked RNC stream (method byte 0x81): a count of chunks after the sizes, then their packed sizes."""
    chunks = [literal_block(output[at:at + chunk_bytes])[18:] for at in range(0, len(output), chunk_bytes)]
    payload = b''.join(chunk + bytes(len(chunk) & 1) for chunk in chunks)
    return (struct.pack(f'>4sIIHHBB{len(chunks)}H', b'RNC\x81', len(output), len(payload), len(chunks), 0,
                        len(chunks) + 1, 0, *map(len, chunks)) + payload)


def _padded_archive(member):
    """Files that begin on the word after a terminator that ends two bytes into one."""
    image, _, table = fixture()
    bank = image[128:table]
    first = 0x800014
    second = first + len(bank)
    control = struct.pack('>5I', 2, first, 0, second, 0) + _control(bank, first) + _control(bank, second)
    files = [(b'audio\\Music.ctl', control), (b'audio\\Music.tbl', image[table:]),
             (b'DATA\\SCREEN\\N_64.EXP', member), (b'DATA\\PICTURE.PCX', b'picture!')]
    header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in files) + b'\xff' * 4
    while len(header) % 4 != 2:
        files[-1] = (b'x' + files[-1][0], files[-1][1])
        header = b''.join(struct.pack('>I', len(data)) + name + b'\0' for name, data in files) + b'\xff' * 4
    return header + b'\x07\x0e' + b''.join(data for _, data in files), len(header) + 2


def test_files_begin_on_the_word_after_the_directory_and_are_named():
    output = bytes(range(256)) * 72  # three 8 KB chunks, the last one short
    archive, payload = _padded_archive(_chunked(output))
    found = sized_archive_audio.regions(archive)
    banks = [row for row in found if row['kind'] == 'audio']
    assert len(banks) == 2 and all(len(bank['samples']) == 2 for bank in banks)
    directory, = [row for row in found if row['kind'] == 'pointer table']
    assert (directory['offset'], directory['offset'] + directory['size'], directory['files']) == (0, payload, 4)
    members = {row['archive_path']: row for row in found if 'archive_path' in row}
    screen = members['data/screen/n_64.exp']
    assert screen['kind'] == 'compressed' and screen['expanded_size'] == len(output)
    assert screen['confidence'] == 'validated' and archive[screen['offset']:screen['offset'] + 4] == b'RNC\x81'
    picture = next(row for path, row in members.items() if path.endswith('picture.pcx'))
    assert picture['kind'] == 'data' and archive[picture['offset']:picture['offset'] + picture['size']] == b'picture!'
    assert sum(row['size'] for row in members.values()) == len(archive) - payload


def test_a_chunked_member_whose_first_chunk_fails_is_a_stored_file():
    archive, _ = _padded_archive(_chunked(bytes(range(256)) * 72))
    archive = bytearray(archive)
    start = archive.find(b'RNC\x81')
    archive[start + 18 + 2*3] ^= 0xff  # the first chunk's Huffman tables
    member = next(row for row in sized_archive_audio.regions(bytes(archive))
                  if row.get('archive_path') == 'data/screen/n_64.exp')
    assert member['kind'] == 'data' and 'expanded_size' not in member


def test_members_are_named_only_once_the_audio_proves_where_files_begin():
    archive, _ = _padded_archive(_chunked(bytes(1000)))
    archive = bytearray(archive)
    archive[archive.find(b'\x07\x0e') + 2 + 3] = 3  # the control no longer counts two banks
    assert not sized_archive_audio.regions(bytes(archive))
