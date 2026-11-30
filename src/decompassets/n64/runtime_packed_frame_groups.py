"""Frame groups corroborated by a reconstructed runtime lookup table."""
import hashlib
import struct

from .. import rnc

_MAX_STREAM = 2 * 1024 * 1024
_MAX_TOTAL = 32 * 1024 * 1024
_MAX_ROWS = 128
_MAX_FRAMES = 256
_MAX_LOOKUP = 16384
_MAX_ENTRIES = 4096


def table(raw, at):
    """Read a sentinel-delimited list of frame counts, repeats and lookup offsets."""
    if at < 2 or raw[at-2:at] != b'\xff\xff':
        return None
    rows, values, total, pos = [], {}, 0, at
    while pos+2 <= len(raw) and len(rows) <= _MAX_ROWS:
        if raw[pos:pos+2] == b'\xff\xff':
            if len(rows) >= 8 and 16 <= total <= _MAX_FRAMES and len(values) >= 32:
                return rows, values, total, pos+2
            return None
        if pos+6 > len(raw):
            return None
        count, repeats, lookup = struct.unpack_from('>HHH', raw, pos)
        if (not 1 <= count <= 64 or not 1 <= repeats <= 32 or total+count > _MAX_FRAMES
                or lookup+count*repeats > _MAX_LOOKUP or len(values)+count*repeats > _MAX_ENTRIES):
            return None
        for k in range(count*repeats):
            index, value = lookup+k, total+k%count
            if index in values:
                return None
            values[index] = value
        rows.append((total, count, repeats, lookup))
        total += count
        pos += 6
    return None


def _runtime(values, snapshots):
    """Find one table base that agrees with every reconstructed entry."""
    keys = sorted(values)
    runs, run = [], []
    for key in keys:
        if run and key != run[-1]+1:
            runs.append(run)
            run = []
        run.append(key)
    if run:
        runs.append(run)
    anchor = max(runs, key=len)
    if len(anchor) < 16:
        return False
    anchor = anchor[:min(len(anchor), 64)]
    if len({values[k] for k in anchor}) < 4:
        return False
    marker = b''.join(values[k].to_bytes(2, 'big') for k in anchor)
    bases = set()
    for ram in snapshots:
        pos = attempts = 0
        while (hit := ram.find(marker, pos)) >= 0:
            pos = hit+1
            attempts += 1
            if attempts > 256:
                return False
            base = hit-2*anchor[0]
            if base < 0 or base+2*(keys[-1]+1) > len(ram) or base % 2:
                continue
            if all(int.from_bytes(ram[base+2*k:base+2*k+2], 'big') == v for k, v in values.items()):
                bases.add(base)
                if len(bases) > 1:
                    return False
    return len(bases) == 1


def _streams(image, check):
    pos = total = 0
    while (pos := image.find(b'RNC\x81', pos)) >= 0:
        check()
        at = pos
        pos += 4
        if at+18 > len(image):
            continue
        size = int.from_bytes(image[at+4:at+8], 'big')
        packed = int.from_bytes(image[at+8:at+12], 'big')
        count = int.from_bytes(image[at+12:at+14], 'big')
        if (not 2 <= count <= 256 or not 0 < size <= _MAX_STREAM or (size+8191)//8192 != count
                or not 0 < packed <= len(image)-at-18-2*count):
            continue
        block = rnc.chunked(image, at, chunk_bytes=8192)
        if not block or len(block['chunks']) != count or block['end'] > at+18+2*count+packed:
            continue
        total += size
        if total > _MAX_TOTAL:
            break
        try:
            raw = rnc.unpack_chunked(image, block, check=check)
        except rnc.RncError:
            continue
        yield at, block, raw


def discover(image, snapshots, poses, check=lambda: None):
    """Bind groups only to a ROM-backed capture and its exact runtime table."""
    if not poses or not snapshots:
        return {}
    found = {}
    for stream, block, raw in _streams(image, check):
        pos = 0
        while (pos := raw.find(b'\xff\xff', pos)) >= 0:
            check()
            at = pos+2
            pos += 2
            if at % 2 or not (parsed := table(raw, at)):
                continue
            rows, values, count, end = parsed
            if not _runtime(values, snapshots):
                continue
            for model, candidates in poses.items():
                for pose in candidates:
                    mesh = pose['meshes'][0]
                    header = mesh['source_header']
                    if header+6 > len(image):
                        continue
                    unique = int.from_bytes(image[header+4:header+6], 'big')
                    stride = unique*6
                    start = header-count*stride
                    frames = mesh['frames']
                    if (not 16 <= unique <= 256 or start < 0 or len(frames) != 2
                            or any(f < start or f >= header or (f-start)%stride for f in frames)):
                        continue
                    indexes = {(f-start)//stride for f in frames}
                    if not any(all(begin <= i < begin+n for i in indexes) for begin,n,_,_ in rows):
                        continue
                    item = dict(stream=stream, stream_size=block['end']-stream,
                                digest=hashlib.sha256(image[stream:block['end']]).hexdigest(),
                                table=at, table_end=end, count=count, pose=pose,
                                frames_digest=hashlib.sha256(image[start:header+6+2*mesh['vertices']]).hexdigest())
                    found.setdefault(model, []).append(item)
                    break
        # Keep the scan bounded even when many resources contain coincidental tables.
        if sum(map(len, found.values())) > 16:
            return {}
    return {key: value[0] for key, value in found.items() if len(value) == 1}
