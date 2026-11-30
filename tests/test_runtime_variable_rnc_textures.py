"""Variable RNC chunks and task-backed records use bounded, reproducible inputs."""
import struct

import pytest

from decompassets import formats, rnc
from decompassets.n64 import runtime_variable_rnc_textures as textures

from .test_rnc import literal_block


def stream(output, chunk_bytes):
    chunks = [literal_block(output[at:at+chunk_bytes])[18:] for at in range(0, len(output), chunk_bytes)]
    table = b''.join(struct.pack('>H', len(chunk)) for chunk in chunks)
    body = b''.join(chunk+bytes(len(chunk) & 1) for chunk in chunks)
    return b'RNC\x81'+struct.pack('>IIH4x', len(output), len(table)+len(body), len(chunks))+table+body


def test_variable_chunks_decode_across_boundaries():
    raw = bytes(range(251))*70
    image = stream(raw, 8192)
    layout = rnc.chunked(image, 0, chunk_bytes=8192)
    assert layout['chunk_bytes'] == 8192
    assert rnc.unpack_chunked(image, layout, 8100, 8300) == raw[8100:8300]
    assert rnc.unpack_chunked(image, layout) == raw
    assert rnc.chunked(image, 0, chunk_bytes=0) is None


def fixture(monkeypatch):
    pixels = bytes(range(32))
    palette = bytes(range(32, 64))
    record = struct.pack('>6I', 2, 16, len(pixels)+24, len(pixels)+64, len(pixels), 1)
    record += pixels+struct.pack('>2I', 32, 1)+palette
    raw = bytearray(8192*100)
    raw[8180:8180+len(record)] = record  # the record crosses a chunk boundary
    table = struct.pack('>100H', *([2]*100))
    image = b'RNC\x81'+struct.pack('>IIH4x', len(raw), 400, 100)+table+bytes(200)
    monkeypatch.setattr(textures.runtime_rnc_task_ci4, 'observations',
                        lambda *_args, **_kwargs: [(pixels, palette, 8, 8, 'rgba5551-be')])
    monkeypatch.setattr(textures.rnc, 'unpack_chunked',
                        lambda _image, _layout, start=0, end=None, **_kwargs: bytes(raw[start:end]))
    return image, raw, pixels, palette


def test_runtime_record_preview_and_changed_resource(monkeypatch):
    image, raw, _, _ = fixture(monkeypatch)
    asset, = textures.regions(image, [b'capture'])
    assert asset['texture_count'] == 1
    result = textures.preview(image, asset, {'texture': 0})
    assert result['media'] == 'image' and result['details']['width'] == 8
    changed = bytearray(image)
    changed[-1] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(bytes(changed), asset, {'texture': 0})
    raw[8180+24+32+8] ^= 1
    with pytest.raises(formats.AssetError):
        textures.preview(image, asset, {'texture': 0})


def test_unconfirmed_or_ambiguous_records_are_not_exposed(monkeypatch):
    image, raw, pixels, _ = fixture(monkeypatch)
    raw[8180+24+32] ^= 1  # palette member header
    assert textures.regions(image, [b'capture']) == []
    raw[8180+24+32] ^= 1
    raw[100:100+len(pixels)] = pixels
    assert textures.regions(image, [b'capture']) == []
    ambiguous = bytearray(image)
    struct.pack_into('>H', ambiguous, 12, 2)
    assert textures.layout(bytes(ambiguous), 0) is None


def test_textures_are_grouped_by_their_compressed_chunk(monkeypatch):
    image, raw, pixels, palette = fixture(monkeypatch)
    other = bytes(range(64, 96))
    n = len(other)
    record = struct.pack('>6I', 2, 16, n+24, n+64, n, 1)+other+struct.pack('>2I', 32, 1)+palette
    raw[16384:16384+len(record)] = record
    captures = [(pixels, palette, 8, 8, 'rgba5551-be'), (other, palette, 8, 8, 'rgba5551-be')]
    monkeypatch.setattr(textures.runtime_rnc_task_ci4, 'observations', lambda *_args, **_kwargs: captures)
    assets = textures.regions(image, [b'capture'])
    assert len(assets) == 2 and assets[0]['offset'] != assets[1]['offset']
    assert [asset['texture_count'] for asset in assets] == [1, 1]
    assert all(textures.preview(image, asset, {'texture': 0})['media'] == 'image' for asset in assets)
