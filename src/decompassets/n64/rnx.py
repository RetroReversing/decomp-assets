"""Checked RNX streams and the resources they contain."""

import re
import struct

from .. import formats, rnc
from . import rnc_meshes, rnc_textures, rnx_atlas, scene_records

MAGIC = re.compile(rb'RNX\x01|FILL')
CODEC = 'RNX byte-sum stream'
CODEC_CHAIN = 'RNX page chain'
PAGE = 0x4000
MAX_OUTPUT = formats.MAX_BYTES
MAX_SCAN_OUTPUT = 128 * 1024 * 1024
STREAM = re.compile(rb'RNX\x01|RNC\x01|FILL')
ROW = struct.Struct('>III')
MAX_ROWS = 4096
SUMMED_FILES = 4  # a directory's first files are decoded to check their byte sums; the rest by their headers' sizes


def _page(block, size, variant):
    """Decode one page and name its checksum: a byte sum, or RNC's two CRCs (variant None tries both).

    Two N64 games chain the same 16 KiB pages: one checks each page's output byte sum, the other (689 streams with
    FILL pages, its sound banks among them) keeps RNC's packed and unpacked CRCs. A chain keeps one variant.
    """
    if variant in (None, 'sum'):
        try:
            return rnc.unpack_sum32(block, max_output=size), 'sum'
        except rnc.RncError:
            if variant:
                raise
    return rnc.unpack(block, max_output=size), 'crc'


def unpack(image, offset=0, *, max_output=MAX_OUTPUT, check=lambda: None, charge=lambda _: None, decode=True):
    """Decode independently checked pages up to a final RNC/FILL chunk and END!.

    With decode=False only the page headers are walked: (declared output size, stored extent), unchecked.
    """
    if not 0 <= offset <= len(image) - 8:
        raise rnc.RncError('RNX offset is outside the image.')
    cursor = offset
    chunks = []
    total = 0
    variant = None
    limit = min(len(image), offset + formats.MAX_BYTES)
    while cursor + 8 <= limit:
        check()
        tag = image[cursor:cursor + 4]
        if tag == b'FILL':
            size, fill, reserved = struct.unpack_from('>HBB', image, cursor + 4)
            if not size or reserved:
                break
            following = cursor + 8
        elif tag in (b'RNX\1', b'RNC\1') and cursor + 18 <= limit:
            size, packed = struct.unpack_from('>II', image, cursor + 4)
            if not 0 < size <= PAGE or (tag == b'RNX\1' and size != PAGE) or not 2 <= packed <= PAGE + 64:
                break
            payload_end = cursor + 18 + packed
            following = cursor + ((18 + packed + 7) & ~7)
            if following > limit or any(image[payload_end:following]):
                break
        else:
            break
        total += size
        if total > max_output:
            raise rnc.RncError('RNX expands beyond the output limit.')
        charge(size)
        if not decode:
            decoded = size
        elif tag == b'FILL':
            decoded = bytes((fill,)) * size
        else:
            decoded, variant = _page(b'RNC\1' + bytes(image[cursor + 4:payload_end]), size, variant)
        chunks.append(decoded)
        cursor = following
        if image[cursor:cursor + 4] == b'END!' and cursor + 4 <= limit:
            if tag != b'RNX\1' and (len(chunks) > 1 or tag == b'FILL'):
                return (b''.join(chunks) if decode else sum(chunks)), cursor + 4 - offset
            break
        if tag == b'RNC\1':
            break
    raise rnc.RncError('RNX stream has an invalid page boundary or is missing its END! marker.')


def _single(image, offset):
    """The stored end of a lone RNC chunk written as an RNX stream: the chunk, zeros to 8 bytes, then END!, or None.

    unpack() refuses these (a lone RNC chunk is RNC's own format, claimed by other recognisers), but a game that
    chains pages writes its one-page files the same way, so the padding and END! belong to the chunk.
    """
    if image[offset:offset + 4] != b'RNC\1' or offset + 18 > len(image):
        return None
    packed = struct.unpack_from('>I', image, offset + 8)[0]
    payload_end = offset + 18 + packed
    end = offset + ((18 + packed + 7) & ~7)
    if end + 4 > len(image) or any(image[payload_end:end]) or image[end:end + 4] != b'END!':
        return None
    return end + 4


def terminate(image, assets):
    """Extend each asset that is exactly one RNC chunk over the padding and END! that close it as a stream.

    A game's packs (a 9 MB N64 game: about 350 of them) left these 4- to 11-byte tails between assets, each shown as
    unknown bytes; the chunk's checksums already validated the asset, and the tail is fixed by its length.
    """
    for asset in assets:
        offset, size = asset.get('offset'), asset.get('size')
        if not isinstance(offset, int) or not isinstance(size, int) or image[offset:offset + 4] != b'RNC\1':
            continue
        if size == 18 + struct.unpack_from('>I', image, offset + 8)[0] and (end := _single(image, offset)):
            asset['size'] = end - offset
            asset['stream_terminator'] = 'END!'
    return assets


def _stream(image, offset, max_output, decode):
    """(decoded bytes, stored extent) of the stream at `offset`: an RNX chain, or a lone RNC chunk with END!.

    With decode=False, (the size its headers declare, stored extent).
    """
    try:
        return unpack(image, offset, max_output=max_output, decode=decode)
    except rnc.RncError:
        end = _single(image, offset)
        if end is None:
            raise
        size, packed = struct.unpack_from('>II', image, offset + 4)
        if not decode:
            return size, end - offset
        return _page(bytes(image[offset:offset + 18 + packed]), max_output, None)[0], end - offset


def _directory(image, root, check):
    """The verified entries of a file directory at `root`, or None.

    Rows of (offset from the directory, unpacked size, byte sum of the unpacked file); the first offset is the
    directory's own length, so its files follow it. Every file's headers must declare its size and it must end where
    the next one starts (rounded to 4 bytes); the first files are decoded to check their sums too (every page carries
    its own checksum, which the stream recognisers check).
    """
    size = struct.unpack_from('>I', image, root)[0]
    rows = list(ROW.iter_unpack(image[root:root + size]))
    entries = []
    expected = root + size
    for index, (relative, length, checksum) in enumerate(rows):
        check()
        offset = root + relative
        decode = index < SUMMED_FILES
        if offset != expected or not 0 < length <= MAX_OUTPUT:
            return None
        try:
            data, extent = _stream(image, offset, length, decode)
        except rnc.RncError:
            return None
        if (len(data) != length or sum(data) != checksum) if decode else data != length:
            return None
        entries.append(dict(offset=offset, size=extent, decoded_size=length))
        expected = (offset + extent + 3) & ~3
    return entries


def directories(image, *, check=lambda: None, progress=lambda _: None):
    """File directories in front of packed streams: each a table of (offset, unpacked size, byte sum) rows.

    A 9 MB N64 game keeps six packs this way, each directory followed by its files (RNX chains, lone RNC chunks
    and FILL pages, each closed by END!); its directories were the largest unknown bytes left in its map.
    """
    found = []
    covered = 0
    for match in STREAM.finditer(image):
        check()
        offset = match.start()
        if offset % 4 or offset < covered:
            continue
        # The first row's offset doubles as the directory's length.
        for size in range(2 * ROW.size, min(offset, MAX_ROWS * ROW.size) + 1, ROW.size):
            root = offset - size
            if struct.unpack_from('>I', image, root)[0] != size:
                continue
            entries = _directory(image, root, check)
            if not entries:
                continue
            covered = entries[-1]['offset'] + entries[-1]['size']
            found.append(dict(offset=root, size=size, kind='pointer table', media='metadata', confidence='validated',
                              layout='rnx-directory', label='Packed file directory', entries=entries,
                              reason=f'{len(entries)} rows: every file has its listed size and ends where the next '
                                     f'begins; the first {min(len(entries), SUMMED_FILES)} decode to their byte sums.',
                              preview_settings=dict(format='auto', source='rom', offset=root)))
            progress(dict(phase='Checking packed file directories', done=covered, total=len(image)))
            break
    return found


def directory_preview(asset):
    return dict(media='metadata', title=asset['label'],
                fields={'Files': len(asset['entries']),
                        'First file': f"{asset['entries'][0]['offset']:#x}", 'Stored bytes': sum(e['size'] for e in asset['entries']),
                        'Unpacked bytes': sum(e['decoded_size'] for e in asset['entries'])},
                note=asset['reason'], settings=dict(format='auto', source='rom', offset=asset['offset']))


def _program(image, data, offset, extent):
    """A chain holding the game's packed code, as the per-page scan names it (resources.py), or None.

    An N64 game's program is an RNX chain whose decoded bytes are also in the expanded analysis image. Its pages,
    claimed one by one before chains decoded, were each a 'packed program image' that fonts.py maps back to the
    expanded copy; the whole chain keeps that role and its copy's offset.
    """
    from .resources import _looks_like_code, descriptor
    if not _looks_like_code(data):
        return None
    copy = image.find(data, offset + extent)
    if copy < 0:
        return None
    info = dict(bytes=len(data), expanded_image_offset=copy,
                basis='Exact decoded-byte match elsewhere in this analysis image; code-like MIPS contents.')
    asset = descriptor(offset, extent, 'packed program image', '', info, None,
                       dict(codec=CODEC_CHAIN, packed_bytes=extent, expanded_bytes=len(data)))
    asset['kind'] = 'compressed'
    return asset


def regions(image, *, check=lambda: None, progress=lambda _: None):
    assets = []
    covered = expanded = 0
    def charge(size):
        nonlocal expanded
        expanded += size

    for index, match in enumerate(MAGIC.finditer(image)):
        check()
        offset = match.start()
        if offset < covered or offset % 4:
            continue
        if index % 32 == 0:
            progress(dict(phase='Checking chained RNX resources', done=offset, total=len(image)))
        if index >= 8192 or expanded >= MAX_SCAN_OUTPUT:
            break
        try:
            data, extent = unpack(image, offset, max_output=min(MAX_OUTPUT, MAX_SCAN_OUTPUT - expanded), check=check, charge=charge)
        except rnc.RncError:
            continue
        covered = offset + extent
        items = rnc_textures.layout(data)
        program = _program(image, data, offset, extent)
        if program:
            asset = program
        elif items:
            asset = rnc_textures.asset(items, offset, extent)
        elif tiles := rnx_atlas.layout(data):
            asset = rnx_atlas.asset(tiles, offset, extent)
        elif mesh := rnc_meshes.asset(data, offset, extent):
            asset = mesh
        elif records := scene_records.asset(data, offset, extent):
            asset = records
        else:
            asset = dict(offset=offset, size=extent, kind='compressed',
                         confidence='validated', media='metadata', layout='rnx-stream',
                         label='RNX resource',
                         preview_settings=dict(format='auto', source='decoded', offset=0, block_offset=offset))
        asset['reason'] = 'RNX page extents, output byte sums and the stream terminator passed validation.'
        asset['decoded_size'] = len(data)
        assets.append(asset)
    return assets


def preview(data, asset):
    fields = {'Decoded bytes': len(data), 'Stored bytes': asset['size']}
    if data[:4].isascii() and data[:4].isalnum():
        fields['Payload signature'] = data[:4].decode('ascii')
    return dict(media='metadata', title=asset['label'], fields=fields, note=asset['reason'],
                settings=dict(format='auto', source='rom', offset=asset['offset']))
