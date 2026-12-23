"""The songs and sound samples a block-puzzle game keeps in two of its tagged archives.

A song or sound effect is a member that begins `DCM1`: a byte of channels and one of instruments, the little-endian
size of what follows the instrument table and a word of zero, then 16-byte instruments. In a song, what follows is the
big-endian length of the command stream and the stream itself, compressed; in an effect it is the stream as it is.

- The compression is a byte LZ over a 4 KiB ring that starts filled with a fixed pattern. A control byte under 16
  starts that many literals plus one; any other copies `(control >> 4) + 2` bytes from the ring place
  `(control & 15) << 8 | next`, an absolute place, not a distance.
- An instrument is its length, loop start and loop end in samples (little-endian words), flags (1: 16-bit, 4: looped),
  a zero and the number of its sample: a slot of the other archive, which holds exactly that many samples. 8-bit
  samples are signed; 16-bit ones are little-endian, swapped by the game as it loads them.
- The stream is one command per channel per tick. A byte with its top bit set leaves its slot and that many more
  empty. Otherwise its bits say what follows: 0x40 the playback rate, 0x20 the volume, 0x10 the pan, 0x08 the
  instrument, 0x04 where in the sample to start, 0x01 a change of tempo; 0x02 starts the note.

The rate is in hertz (two bits of exponent, then the game's 8363 × 1712 period arithmetic against its 36 kHz output,
with anything from twice that played as 36 kHz), volume is heard as its square root, and a tick lasts 2.5 s over the
tempo, as in a tracker module.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass

from .borg_dcm import Event

_MAGIC = b'DCM1'
_HEADER = 14
_INSTRUMENT = struct.Struct('<IIIBBH')
_RING = 4096
_MAX_STREAM = 4 * 1024 * 1024
_EXPONENTS = (0, 0x4000, 0xc000, 0x1c000)
_PERIOD_CLOCK = 0xda7a68
_OUTPUT_RATE = 36000
_TICK_US = 20000
_OFFSET_SAMPLES = 128

SIXTEEN_BIT, LOOPED = 1, 4


@dataclass(frozen=True, slots=True)
class Instrument:
    length: int
    loop_start: int
    loop_end: int
    flags: int
    sample: int

    @property
    def size(self):
        """The bytes its sample takes in the archive."""
        return self.length*(2 if self.flags & SIXTEEN_BIT else 1)


@dataclass(frozen=True, slots=True)
class Song:
    channels: int
    instruments: tuple
    stream: bytes
    packed: bool


def _ring():
    ring = bytearray(_RING)
    for value in range(256):
        ring[value] = value
        ring[256+value] = 255-value
        ring[512+4*value:516+4*value] = bytes((value,))*4
    ring[1536:] = bytes(at & 255 for at in range(1536, _RING))
    return ring


def unpack(data, expanded):
    """The `expanded` bytes the stream holds, using all of it, or None."""
    ring, out, at, write = _ring(), bytearray(), 0, 0
    while at < len(data) and len(out) < expanded:
        control = data[at]
        at += 1
        if control < 16:
            chunk = data[at:at+control+1]
            if len(chunk) != control+1:
                return None
            at += control+1
            for value in chunk:
                ring[write] = value
                write = (write+1) % _RING
            out += chunk
        else:
            if at >= len(data):
                return None
            place = (control & 15) << 8 | data[at]
            at += 1
            # A byte at a time: a copy may read what it has just written.
            for _ in range((control >> 4)+2):
                value = ring[place]
                place = (place+1) % _RING
                ring[write] = value
                write = (write+1) % _RING
                out.append(value)
    return bytes(out) if at == len(data) and len(out) == expanded else None


def song(body):
    """The song a member holds, or None if it isn't one."""
    if len(body) < _HEADER or body[:4] != _MAGIC:
        return None
    channels, count = body[4], body[5]
    size, zero = struct.unpack_from('<II', body, 6)
    table = _HEADER+_INSTRUMENT.size*count
    if not 1 <= channels <= 64 or not count or zero or size <= 4 or len(body)-table-size not in (0, 1):
        return None
    instruments = []
    for at in range(_HEADER, table, _INSTRUMENT.size):
        length, loop_start, loop_end, flags, blank, sample = _INSTRUMENT.unpack_from(body, at)
        if blank or not length or loop_end > length or (flags & LOOPED and loop_start >= loop_end):
            return None
        instruments.append(Instrument(length, loop_start, loop_end, flags, sample))
    expanded = int.from_bytes(body[table:table+4], 'big')
    # An effect's first command byte makes a "length" far past any song's.
    if 0 < expanded <= _MAX_STREAM:
        stream = unpack(body[table+4:table+size], expanded)
        return Song(channels, tuple(instruments), stream, True) if stream is not None else None
    return Song(channels, tuple(instruments), bytes(body[table:table+size]), False)


def hertz(word):
    """The playback rate the game gives the 16-bit value in a note."""
    value = (((word & 0x3fff) << (word >> 14))+_EXPONENTS[word >> 14]) & 0xffff
    if not value:
        return 0
    rate = 1712*8363/(_PERIOD_CLOCK//value)
    return round(rate) if rate < 2*_OUTPUT_RATE else _OUTPUT_RATE


def events(found, *, until=None):
    """(events, milliseconds) of one pass through the song, or of its first `until` milliseconds.

    A ValueError says the stream is not a whole number of well-formed ticks.
    """
    stream, at, skip, time, tick = found.stream, 0, 0, 0, _TICK_US
    instrument, offsets, out = [None]*found.channels, [0]*len(found.instruments), []

    def byte():
        nonlocal at
        if at >= len(stream):
            raise ValueError('The song stream ends inside a command.')
        at += 1
        return stream[at-1]

    while at < len(stream) and (until is None or time < until*1000):
        for channel in range(found.channels):
            if skip:
                skip -= 1
                continue
            command = byte()
            if command & 0x80:
                skip = command & 0x7f
                continue
            rate = volume = pan = None
            if command & 0x40:
                low = byte()
                rate = hertz(low | byte() << 8)
            if command & 0x20:
                # The mixer takes gains in 255ths.
                volume = round(255*math.sqrt(byte() or 1)/16)
            if command & 0x10:
                pan = 2*(byte() >> 1)
            if command & 0x08:
                number = byte()
                if number >= len(found.instruments):
                    raise ValueError('The song names an instrument it does not have.')
                instrument[channel] = number
            if command & 0x04:
                start_at = byte()*_OFFSET_SAMPLES
                if instrument[channel] is not None:
                    offsets[instrument[channel]] = start_at
            if command & 0x01:
                effect = byte()
                if effect & 0x40:
                    tempo = byte()
                    tick = 2500000//tempo if tempo else tick
                if effect & 0x20:
                    byte()
            start = bool(command & 0x02) and instrument[channel] is not None
            number = instrument[channel] if start else None
            out.append(Event(time//1000, channel, rate, volume, pan, number,
                             offsets[number] if start else 0, start, False))
        time += tick
    return out, time//1000
