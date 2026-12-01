"""Bounded linear motion tracks embedded in a packed FORM model.

The model loader names each MTN1 target by an OBJ1 global ID. The game reads
0x49 tracks as time/value pairs and linearly interpolates them; other track
encodings and target kinds are left for a separate preview.
"""
import math
import struct

_TYPES = {0x17: 'Translation', 0x4c: 'Rotation', 0x1b: 'Scale'}
_AXES = {0x45: 'X', 0x46: 'Y', 0x47: 'Z'}


def parse(data):
    """Return one complete supported embedded clip, or None without guessing."""
    if len(data) < 8 or data[:4] != b'FORM':
        return None
    chunks, objects, at = [], None, 8
    while at + 8 <= len(data):
        tag = data[at:at+4]
        at += 4
        if tag == b'HBIN':
            if data[at:at+4] != b'MODE':
                return None
            at += 4
        if at + 4 > len(data):
            return None
        size = int.from_bytes(data[at:at+4], 'big')
        at += 4
        if at + size > len(data):
            return None
        chunk = data[at:at+size]
        if tag == b'MTN1':
            chunks.append(chunk)
        elif tag == b'OBJ1':
            if objects is not None:
                return None
            objects = chunk
        at += size + (size & 1)
    if at != len(data) or not chunks or objects is None or len(objects) < 4:
        return None
    count = int.from_bytes(objects[:2], 'big')
    if not 1 <= count <= 4096:
        return None
    ids, at, index = {}, 4, 0
    for _ in range(count):
        if at + 5 > len(objects):
            return None
        length, kind, identity = struct.unpack_from('>HBH', objects, at)
        end = at + 2 + length
        if length < 3 or end > len(objects):
            return None
        if kind == 0x3d:
            ids.setdefault(identity, []).append(index)
            index += 1
        at = end
    if at != len(objects):
        return None
    tracks, seen, frames = [], set(), 0
    for chunk in chunks:
        if len(chunk) < 5:
            return None
        identity, count, end_frame = struct.unpack_from('>HBH', chunk)
        frames = max(frames, end_frame)
        at = 5
        for _ in range(count):
            if at + 3 > len(chunk):
                return None
            length = int.from_bytes(chunk[at:at+2], 'big')
            end = at + 2 + length
            if length < 10 or end > len(chunk):
                return None
            record = chunk[at+2:end]
            at = end
            if (record[0] != 0x0d or record[1] not in _TYPES or record[6] not in _AXES
                    or record[7] != 0x49 or record[8] != 0x54 or len(ids.get(identity, ())) != 1):
                return None
            key = identity, record[1], record[6]
            nkeys = record[9]
            if key in seen or not nkeys or len(record) != 10 + nkeys*6:
                return None
            seen.add(key)
            values = [struct.unpack_from('>Hf', record, 10 + i*6) for i in range(nkeys)]
            if (values[0][0] != 0 or any(b[0] <= a[0] for a, b in zip(values, values[1:]))
                    or not all(math.isfinite(value) for _, value in values)):
                return None
            tracks.append(dict(kind=_TYPES[record[1]], axis=_AXES[record[6]], object_index=ids[identity][0],
                               keyframes=[(time, value, 0, 0) for time, value in values]))
            if len(tracks) > 1024:
                return None
        if at != len(chunk):
            return None
    if not 1 <= frames <= 600 or not tracks or any(t['keyframes'][-1][0] > frames for t in tracks):
        return None
    return dict(frames=frames, tracks=tracks)
