"""FORM geometry must stay bounded by its filesystem and chunk headers."""
import base64
import struct

import pytest

from decompassets import n64
from decompassets.formats import AssetError
from decompassets.n64 import mainfs, mainfs_embedded_motion, mainfs_models

from .test_mainfs import GREEN, RED, filesystem, form, lz
from .test_mainfs_animation import animation
from .test_rom_assets import pixels


def model():
    vertices = struct.pack('>HHf', 4, 0, 0.5)
    vertices += b''.join(struct.pack('>hhhbbb', *xyz, 0, 0, 127)
                         for xyz in ((0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0)))
    faces = struct.pack('>HHI', 1, 0, 0) + b'\x35'
    faces += b''.join(struct.pack('>Hhff', i, 0, float(i & 1), float(i >> 1)) for i in range(4))
    faces += bytes(5)
    return form([(b'VTX1', vertices), (b'FAC1', faces)])


def test_model_found_and_previewed_with_quad_split():
    raw = model()
    image = bytes(0x40) + filesystem([[(1, raw, lz(raw))], []]) + bytes(8)
    found = [a for a in n64.regions(image) if a.get('layout') == mainfs_models.LAYOUT]
    assert len(found) == 1
    preview = n64.preview(image, found[0], {})
    assert preview['vertices'][2] == [10, 10, 0]
    assert [s['indices'] for s in preview['surfaces']] == [[0, 1, 2], [0, 2, 3]]


def test_basic_object_hierarchy_places_geometry_in_parent_space():
    transform = lambda *values: struct.pack('>9f', *values)
    root = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HH', 1, 1)
    root += transform(10, 20, 0, 0, 0, 90, 1, 1, 1)
    mesh = b'\x3a' + struct.pack('>H', 1) + struct.pack('>BHH', 0, 0, 1)
    mesh += transform(2, 0, 0, 0, 0, 0, 2, 1, 1)
    objects = struct.pack('>HH', 2, 0) + struct.pack('>H', len(root)) + root + struct.pack('>H', len(mesh)) + mesh
    raw = model()
    raw = raw[:4] + struct.pack('>I', len(raw)+len(objects)+(len(objects) & 1)) + raw[8:]
    raw += b'OBJ1' + struct.pack('>I', len(objects)) + objects + bytes(len(objects) & 1)
    local, _ = mainfs_models.geometry(raw)
    placed, surfaces = mainfs_models.geometry(raw, place=True)
    assert local[0] == [0, 0, 0]
    assert abs(placed[0][0]-10) < 1e-6 and abs(placed[0][1]-22) < 1e-6
    assert abs(placed[1][0]-10) < 1e-6 and abs(placed[1][1]-42) < 1e-6
    assert len(surfaces) == 2


def test_selected_animation_generates_bounded_model_frames():
    frame = struct.pack('>9f', 10, 0, 0, 0, 0, 0, 1, 1, 1)
    identity = struct.pack('>9f', 0, 0, 0, 0, 0, 0, 1, 1, 1)
    root = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HH', 1, 1) + frame
    mesh = b'\x3a' + struct.pack('>H', 1) + struct.pack('>BHH', 0, 0, 1) + identity
    objects = struct.pack('>HH', 2, 0) + b''.join(struct.pack('>H', len(x)) + x for x in (root, mesh))
    raw = model() + b'OBJ1' + struct.pack('>I', len(objects)) + objects + bytes(len(objects) & 1)
    anim = bytearray(animation())
    anim[55] = 0  # the first group node
    image = bytes(0x40) + filesystem([[(1, raw, lz(raw)), (1, anim, lz(anim))], []]) + bytes(8)
    asset = next(a for a in mainfs_models.regions(image) if a['layout'] == mainfs_models.LAYOUT)
    offset = mainfs.files(image, asset['root'])[1][2]
    result = mainfs_models.preview(image, asset, {'animation': offset})
    assert result['animation']['frames'] == 60
    assert result['animation']['vertex_frames'][0][0] == [1.5, 0, 0]
    assert result['animation']['vertex_frames'][-1][0] == [1.5, 0, 0]
    with pytest.raises(AssetError, match='animation file'):
        mainfs_models.preview(image, asset, {'animation': offset + 1})
    anim[55] = 9
    with pytest.raises(AssetError, match='do not match'):
        image = bytes(0x40) + filesystem([[(1, raw, lz(raw)), (1, anim, lz(anim))], []]) + bytes(8)
        mainfs_models.preview(image, asset, {'animation': offset})


def test_animation_interpolates_tracks_and_rejects_duplicates():
    track = dict(kind='Translation', axis='X', object_index=0, keyframes=[(0, 2, 0, 0), (10, 12, 0, 0)])
    assert mainfs_models._animation_overrides([track], 5) == {0: {0: 7}}
    assert mainfs_models._animation_overrides([track], 20) == {0: {0: 12}}
    with pytest.raises(AssetError, match='duplicate'):
        mainfs_models._animation_overrides([track, track], 5)


def test_embedded_motion_resolves_object_id_and_animates_model():
    transform = struct.pack('>9f', 0, 0, 0, 0, 0, 0, 1, 1, 1)
    root = b'\x3d' + struct.pack('>HHH', 0, 1, 42) + transform
    group = b'\x3d' + struct.pack('>HHH', 42, 1, 1) + transform
    mesh = b'\x3a' + struct.pack('>HBHH', 1, 0, 0, 1) + transform
    objects = struct.pack('>HH', 3, 0) + b''.join(struct.pack('>H', len(x)) + x for x in (root, group, mesh))
    track = bytes([0x0d, 0x17, 0, 0, 0, 0, 0x45, 0x49, 0x54, 2])
    track += struct.pack('>HfHf', 0, 0, 10, 20)
    motion = struct.pack('>HBHH', 42, 1, 10, len(track)) + track
    base = model()
    raw = base + b'OBJ1' + struct.pack('>I', len(objects)) + objects + bytes(len(objects) & 1)
    raw += b'MTN1' + struct.pack('>I', len(motion)) + motion + bytes(len(motion) & 1)
    image = bytes(0x40) + filesystem([[(1, raw, lz(raw))], []]) + bytes(8)
    asset = mainfs_models.regions(image)[0]
    assert asset['embedded_animation'] == {'frames': 10, 'tracks': 1}
    result = mainfs_models.preview(image, asset, {'animation': 'embedded'})
    assert result['animation']['vertex_frames'][0][0] == [0, 0, 0]
    assert result['animation']['vertex_frames'][5][0] == [10, 0, 0]
    assert 'embedded linear tracks' in result['note']
    unsupported = bytearray(raw)
    unsupported[unsupported.index(b'MTN1') + 8 + 5 + 2 + 7] = 0x23
    assert mainfs_embedded_motion.parse(unsupported) is None


def test_repeated_mesh_references_are_instances_and_cycles_are_rejected():
    vertices = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    surfaces = [dict(indices=[0, 1, 2])]
    frame = struct.pack('>9f', 0, 0, 0, 0, 0, 0, 1, 1, 1)
    root = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HHH', 2, 1, 1) + frame
    mesh = b'\x3a' + struct.pack('>H', 1) + struct.pack('>BHH', 0, 0, 1) + frame
    objects = struct.pack('>HH', 2, 0) + struct.pack('>H', len(root)) + root + struct.pack('>H', len(mesh)) + mesh
    placed = mainfs_models._place(objects, vertices, surfaces, [(0, 1)])
    assert placed is not None and len(placed[1]) == 2 and len(placed[0]) == 6
    assert mainfs_models._place(objects[:-1], vertices, surfaces, [(0, 1)]) is None
    cycle = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HH', 1, 0) + frame
    cyclic_objects = struct.pack('>HHH', 1, 0, len(cycle)) + cycle
    assert mainfs_models._place(cyclic_objects, vertices, surfaces, [(0, 1)]) is None


def test_detected_model_counts_include_mesh_instances():
    frame = struct.pack('>9f', 0, 0, 0, 0, 0, 0, 1, 1, 1)
    root = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HHH', 2, 1, 1) + frame
    mesh = b'\x3a' + struct.pack('>H', 1) + struct.pack('>BHH', 0, 0, 1) + frame
    objects = struct.pack('>HH', 2, 0) + b''.join(struct.pack('>H', len(x)) + x for x in (root, mesh))
    raw = model() + b'OBJ1' + struct.pack('>I', len(objects)) + objects + bytes(len(objects) & 1)
    image = bytes(0x40) + filesystem([[(1, raw, lz(raw))], []]) + bytes(8)
    asset = next(a for a in mainfs_models.regions(image) if a['layout'] == mainfs_models.LAYOUT)
    preview = mainfs_models.preview(image, asset, {})
    assert (asset['vertices'], asset['triangles']) == (8, 4)
    assert (len(preview['vertices']), preview['triangles']) == (8, 4)


def test_global_object_id_can_name_a_group_of_meshes():
    def frame(x):
        return struct.pack('>9f', x, 0, 0, 0, 0, 0, 1, 1, 1)

    root = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HH', 1, 7) + frame(10)
    first = b'\x3a' + struct.pack('>H', 7) + struct.pack('>BHH', 0, 0, 1) + frame(2)
    second = b'\x3a' + struct.pack('>H', 7) + struct.pack('>BHH', 0, 1, 1) + frame(3)
    objects = struct.pack('>HH', 3, 0) + b''.join(struct.pack('>H', len(x)) + x for x in (root, first, second))
    vertices = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    surfaces = [dict(indices=[0, 1, 2]), dict(indices=[0, 1, 2])]
    placed = mainfs_models._place(objects, vertices, surfaces, [(0, 1), (1, 2)])
    assert placed is not None and len(placed[1]) == 2
    assert placed[0][0] == [12, 0, 0] and placed[0][3] == [13, 0, 0]


def test_static_skeleton_places_child_meshes_and_rejects_broken_links():
    def transform(x):
        return struct.pack('>9f', x, 0, 0, 0, 0, 0, 1, 1, 1)

    def obj(kind, identity, payload):
        body = struct.pack('>BH', kind, identity) + payload
        return struct.pack('>H', len(body)) + body

    objects = struct.pack('>HH', 3, 0)
    objects += obj(0x10, 0, struct.pack('>H', 9) + transform(10))
    objects += obj(0x3a, 1, struct.pack('>BHH', 0, 0, 1) + transform(0))
    objects += obj(0x3a, 2, struct.pack('>BHH', 0, 1, 1) + transform(0))

    def joint(identity, x, parent):
        entry = bytearray(56)
        struct.pack_into('>H', entry, 1, identity)
        entry[3:39] = transform(x)
        struct.pack_into('>H', entry, 0x35, parent)
        return entry

    skeleton = struct.pack('>HB', 9, 2) + joint(1, 2, 1) + joint(2, 3, 0)
    vertices = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    surfaces = [dict(indices=[0, 1, 2]), dict(indices=[0, 1, 2])]
    placed, out = mainfs_models._place(objects, vertices, surfaces, [(0, 1), (1, 2)], [skeleton])
    assert len(out) == 2
    assert sorted(placed[s['indices'][0]][0] for s in out) == [12, 15]
    assert mainfs_models._place(objects, vertices, surfaces, [(0, 1), (1, 2)], []) is None
    assert mainfs_models._place(objects, vertices, surfaces, [(0, 1), (1, 2)], [skeleton[:-1]]) is None
    assert mainfs_models._place(objects, vertices, surfaces, [(0, 1), (1, 2)], [skeleton, skeleton]) is None
    bad_sibling = bytearray(skeleton)
    struct.pack_into('>H', bad_sibling, 3 + 56 + 0x33, 2)
    assert mainfs_models._place(objects, vertices, surfaces, [(0, 1), (1, 2)], [bad_sibling]) is None


def test_unrecognized_non_mesh_objects_are_labeled_partial():
    frame = struct.pack('>9f', 2, 0, 0, 0, 0, 0, 1, 1, 1)
    root = b'\x3d' + struct.pack('>H', 0) + struct.pack('>HHH', 2, 1, 2) + frame
    mesh = b'\x3a' + struct.pack('>H', 1) + struct.pack('>BHH', 0, 0, 1) + frame
    unknown = b'\x61' + struct.pack('>H', 2) + frame
    objects = struct.pack('>HH', 3, 0) + b''.join(struct.pack('>H', len(x)) + x for x in (root, mesh, unknown))
    vertices = [[0, 0, 0], [1, 0, 0], [0, 1, 0]]
    surfaces = [dict(indices=[0, 1, 2])]
    partial = []
    placed = mainfs_models._place(objects, vertices, surfaces, [(0, 1)], partial_info=partial)
    assert placed is not None and partial == [True]
    assert placed[0][0] == [4, 0, 0]
    assert mainfs_models._place(objects, vertices, surfaces, [(0, 1), (0, 1)]) is None


def colored_model(mode, *, invalid_table=False, duplicate_colors=False):
    vertices = struct.pack('>HHf', 4, 0, 0.5)
    vertices += b''.join(struct.pack('>hhhbbb', *xyz, 0, 0, 127)
                         for xyz in ((0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0)))
    faces = struct.pack('>HHI', 1, 0, 0) + b'\x35'
    faces += b''.join(struct.pack('>Hhff', i, i % 3, float(i & 1), float(i >> 1)) for i in range(4))
    faces += struct.pack('>hhB', 1, -1, mode)
    colors = struct.pack('>H', 3) + bytes.fromhex('ff0000ff 00ff00ff 0000ffff')
    materials = struct.pack('>H', 3) + b''.join(struct.pack('>HHHfH', 0, i, 0, 1.0, 0) for i in range(3))
    if invalid_table:
        materials = materials[:-1]
    chunks = [(b'VTX1', vertices), (b'FAC1', faces), (b'COL1', colors), (b'MAT1', materials)]
    if duplicate_colors:
        chunks.append((b'COL1', colors))
    return form(chunks)


def test_model_face_and_vertex_colors_follow_material_indices():
    red, green, blue = [255, 0, 0, 255], [0, 255, 0, 255], [0, 0, 255, 255]
    _, face = mainfs_models.geometry(colored_model(0x36))
    assert [surface['colors'] for surface in face] == [[green]*3, [green]*3]
    _, vertex = mainfs_models.geometry(colored_model(0x37))
    assert [surface['colors'] for surface in vertex] == [[red, green, blue], [red, blue, red]]


def test_missing_ambiguous_or_invalid_color_metadata_does_not_guess_colors():
    for raw in (colored_model(0x36, invalid_table=True), colored_model(0x37, duplicate_colors=True),
                colored_model(0x99), model()):
        _, surfaces = mainfs_models.geometry(raw)
        assert all(surface['colors'] == [[255, 255, 255, 255]]*3 for surface in surfaces)


def textured_model(*, bitmap_id=12, attribute_id=12, wrap=(0x2d, 0x2e), duplicate=False, bad_size=False):
    vertices = struct.pack('>HHf', 3, 0, 1.0)
    vertices += b''.join(struct.pack('>hhhbbb', *xyz, 0, 0, 127)
                         for xyz in ((0, 0, 0), (20, 0, 0), (0, 20, 0)))
    faces = struct.pack('>HHI', 1, 0, 0) + b'\x16'
    faces += b''.join(struct.pack('>Hhff', i, 0, float(i == 1), float(i == 2)) for i in range(3))
    faces += struct.pack('>hhB', 0, 0, 0x36)
    bitmap = struct.pack('>HHBHHH', bitmap_id, 0x128, 0, 4, 2, 7) + bytes(4) + struct.pack('>H', 8) + bytes([1, 0]*4)
    attribute = bytearray(12)
    struct.pack_into('>H', attribute, 0, 11 if bad_size else 10)
    attribute[5:7] = bytes(wrap)
    struct.pack_into('>H', attribute, 10, attribute_id)
    chunks = [(b'VTX1', vertices), (b'FAC1', faces), (b'PAL1', struct.pack('>HH', 7, 2)+GREEN+RED),
              (b'BMP1', bitmap), (b'ATR1', struct.pack('>H', 1)+attribute)]
    if duplicate:
        chunks.append((b'BMP1', bitmap))
    return form(chunks)


def test_model_faces_bind_embedded_texture_and_axis_wraps():
    raw = textured_model()
    image = bytes(0x40) + filesystem([[(1, raw, lz(raw))], []]) + bytes(8)
    asset = next(a for a in n64.regions(image) if a.get('layout') == mainfs_models.LAYOUT)
    shown = n64.preview(image, asset, {})
    assert shown['surfaces'][0]['material'] == 1
    material = shown['materials'][1]
    assert (material['wrap_s'], material['wrap_t']) == ('repeat', 'clamp')
    rgba = pixels(base64.b64decode(material['image'].split(',')[1]))
    assert rgba[:8] == bytes([255, 0, 0, 255, 0, 255, 0, 255])


def test_ambiguous_or_unbounded_texture_links_stay_untextured():
    for raw in (textured_model(attribute_id=99), textured_model(duplicate=True), textured_model(bad_size=True),
                textured_model(wrap=(0x2d, 0xff))):
        assert mainfs_models._textures(raw) == ([], {})


def test_rejects_truncated_or_invalid_faces():
    raw = model()
    assert mainfs_models.geometry(raw[:-1]) is None
    bad = bytearray(raw)
    pos = bad.index(b'FAC1') + 8 + 8
    bad[pos] = 0x30
    assert mainfs_models.geometry(bytes(bad)) is None
    bad[pos] = 0x35
    struct.pack_into('>H', bad, pos+1, 9)
    assert mainfs_models.geometry(bytes(bad)) is None


def test_final_file_does_not_cover_the_rest_of_the_cartridge():
    raw = model()
    image = bytes(0x40) + filesystem([[], [(1, raw, lz(raw))]]) + bytes(4096)
    found = mainfs_models.regions(image)
    assert len(found) == 1
    assert found[0]['size'] == 8 + len(raw)
    assert found[0]['offset'] + found[0]['size'] < len(image)
