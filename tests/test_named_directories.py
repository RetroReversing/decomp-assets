import struct

from decompassets.n64 import named_directories


def container(files=20, break_name=False):
    """A container: header, data, index, records, then names."""
    payloads = [bytes([n+1])*8 for n in range(files)]
    offsets = [8*n+4 for n in range(files)]  # from four bytes past the header
    index = 16+8*files
    start = index+8
    names_at = start+16*files
    names = [f'FILE{n:02d}'.encode()+b'\0' for n in range(files)]
    name_offsets = [names_at+sum(map(len, names[:n])) for n in range(files)]
    body = bytearray(struct.pack('>2I', 1, index)+bytes(8)+b''.join(payloads))
    body += bytes(index-len(body))+struct.pack('>2I', start, files)
    body += b''.join(struct.pack('>4I', name+(1 if break_name and n == 3 else 0), offsets[n]+8, 8, 0)
                     for n, name in enumerate(name_offsets))
    return bytes(body+b''.join(names))


def test_maps_the_directory_and_its_files():
    image = container()
    found = named_directories.regions(image)
    directory = found[0]
    assert directory['confidence'] == 'validated' and directory['offset']+directory['size'] == len(image)
    assert [r['label'] for r in found[1:3]] == ['File FILE00', 'File FILE01']
    assert found[1]['offset'] == 16 and found[1]['size'] == 8


def test_refuses_a_name_that_does_not_start_a_string():
    assert named_directories.regions(container(break_name=True)) == []


def test_refuses_too_few_files_and_noise():
    assert named_directories.regions(container(files=4)) == []
    assert named_directories.regions(bytes(range(256))*64) == []
