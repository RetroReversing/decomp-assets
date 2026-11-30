"""Inspect bounded animation clips in named cartridge resource directories."""

import hashlib
import math
import struct

from .. import formats
from . import lzo_resource_audio

_MAX_CLIPS = 512
_MAX_FRAMES = 4096
_MAX_JOINTS = 128
_MAX_SIZE = 4 * 1024 * 1024


def _clips(data, check):
    if len(data) < 36:
        return None
    table_size = struct.unpack_from('>I', data, 12)[0]
    if table_size % 16 or not 2 <= table_size//16 <= _MAX_CLIPS or 4+table_size > len(data):
        return None
    count = table_size//16
    rows = [struct.unpack_from('>4I', data, 4+16*i) for i in range(count)]
    for i, (frames, joints, offset, mode) in enumerate(rows):
        check()
        if not 1 <= frames <= _MAX_FRAMES or not 1 <= joints <= _MAX_JOINTS or mode not in (0, 1):
            return None
        end = 4+offset+frames*12+joints*(16+4*(frames-1) if mode else frames*16)
        next_at = 4+rows[i+1][2] if i+1 < count else len(data)
        if offset < table_size or end != next_at or end > len(data):
            return None
        start = 4+offset
        for value, in struct.iter_unpack('>f', data[start:start+frames*12]):
            if not math.isfinite(value) or abs(value) > 1_000_000:
                return None
        base = start+frames*12
        rotations = joints if mode else joints*frames
        for at in range(base, base+rotations*16, 16):
            quaternion = struct.unpack_from('>4f', data, at)
            norm = sum(value*value for value in quaternion)
            if not math.isfinite(norm) or not 0.98 <= norm <= 1.02:
                return None
    return rows


def regions(image, *, check=lambda: None, progress=lambda _: None):
    result = []
    for directory in lzo_resource_audio.directories(image, check=check):
        for name, (start, packed, size, kind) in directory.items():
            if not name.endswith(b'.ani') or kind != 5 or size != packed or size > _MAX_SIZE:
                continue
            data = image[start:start+size]
            rows = _clips(data, check)
            if rows is None:
                continue
            for index, (frames, joints, offset, mode) in enumerate(rows):
                at = 4+offset
                end = 4+rows[index+1][2] if index+1 < len(rows) else size
                result.append(dict(offset=start+at, size=end-at, kind='animation', media='metadata',
                    label=f'Animation {index+1}', layout='lzo-named-animation', confidence='validated',
                    animation_frames=frames, joints=joints, rotation_encoding=mode,
                    record_offset=start+4+16*index, record_digest=hashlib.sha256(data[4+16*index:20+16*index]).hexdigest(),
                    clip_digest=hashlib.sha256(data[at:end]).hexdigest(),
                    reason='Bounded clip records, finite position tracks and unit quaternions agree. '
                           'The position path is inferred; skeleton and compressed rotation playback are not reconstructed.',
                    preview_settings=dict(format='auto', source='rom', offset=start+at)))
    return result


def preview(image, asset, selection):
    at, size, record = asset['offset'], asset['size'], asset['record_offset']
    if (not 0 <= at < at+size <= len(image) or not 0 <= record <= len(image)-16
            or hashlib.sha256(image[at:at+size]).hexdigest() != asset['clip_digest']
            or hashlib.sha256(image[record:record+16]).hexdigest() != asset['record_digest']):
        raise formats.AssetError('The animation resource changed. Rescan ROM Explorer.')
    frames = asset['animation_frames']
    points = [list(struct.unpack_from('>3f', image, at+i*12)) for i in range(frames)]
    return dict(media='metadata', title=asset['label'],
                fields={'Frames': frames, 'Rotation tracks': asset['joints'],
                        'Rotation data': 'packed' if asset['rotation_encoding'] else 'float quaternions'},
                geometry=dict(vertices=points, edges=[(i, i+1) for i in range(frames-1)],
                              points=list(range(frames)), triangles=0,
                              note='Stored XYZ track, interpreted as a motion path; no skeleton is reconstructed.'),
                settings=asset['preview_settings'])
