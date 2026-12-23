import struct
import zlib

from decompassets.n64 import aligned_deflate


def squeeze(raw):
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    return packer.compress(raw) + packer.flush()


def text(seed):
    return b''.join(f'{seed} row {n * n % 97} of the table\n'.encode() for n in range(80))


def cartridge(count, listed=True):
    files = [text(seed) for seed in range(count)]
    image = bytearray(b'\x11' * 64)
    image += b''.join(struct.pack('>I', len(raw) if listed else len(raw) + 1) for raw in files)
    image += bytes(-len(image) % 16 + 16)
    offsets = []
    for raw in files:
        offsets.append(len(image))
        image += squeeze(raw)
        image += bytes(-len(image) % 16)
        image += bytes(16)
    return bytes(image), offsets


def test_streams_whose_sizes_the_program_lists_are_found():
    image, offsets = cartridge(10)
    found = aligned_deflate.regions(image)
    assert [f['offset'] for f in found] == offsets
    assert all(f['confidence'] == 'validated' for f in found)


def test_unlisted_sizes_or_too_few_streams_are_refused():
    assert not aligned_deflate.regions(cartridge(10, listed=False)[0])
    assert not aligned_deflate.regions(cartridge(7)[0])
