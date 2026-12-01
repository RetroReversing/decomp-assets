"""Bounded MTNX animation tracks in packed main filesystem files.

Track and keyframe layouts follow the public-domain PartyPlanner64 reader.
Model associations and interpolation are separate evidence.
"""
import math
import struct
from collections import Counter

from .. import formats
from . import mainfs

LAYOUT = 'mainfs-mtnx'
_TYPES = {0x17: 'Translation', 0x4c: 'Rotation', 0x1b: 'Scale'}
_AXES = {0x45: 'X', 0x46: 'Y', 0x47: 'Z'}


def parse(data):
    """Return fully bounded track/keyframe data, or None for unsupported input."""
    if len(data) < 24 or data[:4] != b'MTNX':
        return None
    count, frames = struct.unpack_from('>HH', data, 8)
    ds, keys, values = struct.unpack_from('>III', data, 12)
    if not 1 <= count <= 1024 or 24 + count*4 > len(data) or ds + count > len(data):
        return None
    if keys > len(data) or values > len(data):
        return None
    tracks, total = [], 0
    for i in range(count):
        at = struct.unpack_from('>I', data, 24 + i*4)[0]
        if at + 16 > len(data):
            return None
        kind, axis = data[at], data[at+1]
        key_index, data_index, nkeys = struct.unpack_from('>HHH', data, at+10)
        total += nkeys
        if (kind not in _TYPES or axis not in _AXES or nkeys > 4096 or total > 65536
                or keys + (key_index + nkeys)*2 > len(data)
                or values + data_index*4 + nkeys*12 > len(data)):
            return None
        times = struct.unpack_from(f'>{nkeys}H', data, keys + key_index*2) if nkeys else ()
        numbers = struct.unpack_from(f'>{nkeys*3}f', data, values + data_index*4) if nkeys else ()
        if any(b <= a for a, b in zip(times, times[1:])) or not all(math.isfinite(x) for x in numbers):
            return None
        tracks.append(dict(kind=_TYPES[kind], axis=_AXES[axis], object_index=data[at+9],
                           keyframes=[(time, *numbers[3*j:3*j+3]) for j, time in enumerate(times)]))
    return dict(frames=frames, tracks=tracks)


def regions(image, *, check=lambda: None, progress=lambda _: None, **kwargs):
    root, files = mainfs.find(image, check)
    if not files:
        return []
    result = []
    for i, (directory, index, at) in enumerate(files):
        if not i % 64:
            check()
            progress(dict(phase='Reading packed animation files', done=i, total=len(files)))
        try:
            if mainfs.unpack(image, at, mainfs.PEEK)[:4] != b'MTNX':
                continue
            parsed = parse(mainfs.unpack(image, at))
        except (formats.AssetError, struct.error):
            continue
        if not parsed:
            continue
        following = files[i+1][2] if i+1 < len(files) else min(len(image), at + 8 + int.from_bytes(image[at:at+4], 'big'))
        if following <= at:
            continue
        result.append(dict(offset=at, size=following-at, root=root, directory=directory, file=index,
                           kind='animation', media='metadata', layout=LAYOUT, confidence='validated',
                           animation_family=LAYOUT, animation_group=root,
                           label=f'Animation {directory}/{index}', frames=parsed['frames'],
                           tracks=len(parsed['tracks']), preview_settings=dict(format='auto', source='rom', offset=at),
                           reason='The packed file and its animation tracks and keyframes are bounded and consistent.'))
    return result


def preview(image, asset, selection):
    files = mainfs.files(image, asset['root'])
    if not files or (asset['directory'], asset['file'], asset['offset']) not in files:
        raise formats.AssetError('The filesystem changed. Rescan ROM Explorer.')
    parsed = parse(mainfs.unpack(image, asset['offset']))
    if not parsed:
        raise formats.AssetError('The animation changed. Rescan ROM Explorer.')
    tracks = parsed['tracks']
    kinds = Counter(t['kind'] for t in tracks)
    fields = {'Frames': parsed['frames'], 'Tracks': len(tracks), 'Keyframes': sum(len(t['keyframes']) for t in tracks),
              'Track types': ', '.join(f'{kind}: {count}' for kind, count in sorted(kinds.items()))}
    for i, track in enumerate(tracks):
        keyframes = track['keyframes']
        first = f"frame {keyframes[0][0]} = {keyframes[0][1]:.6g}" if keyframes else 'no keyframes'
        fields[f'Track {i+1}'] = (f"Object index {track['object_index']} · {track['kind']} {track['axis']} · "
                                  f"{len(keyframes)} keyframes · {first}")
    return dict(media='metadata', title=asset['label'], fields=fields,
                note='Track object indices and values are shown without a model association or animation playback.',
                settings=asset['preview_settings'])
