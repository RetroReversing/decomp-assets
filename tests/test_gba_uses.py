"""What the code does with bytes nothing else describes, the variables it starts with, and checksum tables."""
import hashlib
import struct
import zlib

import pytest

from decompassets import crc_tables, gba
from decompassets.gba import cheat_lists, screen_maps, startup, uses

ROM, RAM = 0x08000000, 0x02000000
PUSH, POP = 0xb500, 0xbd00
START, CODE, DATA, VARIABLES = 0xc0, 0x200, 0x1000, 0x2000


def arm(*words):
    return struct.pack(f'<{len(words)}I', *words)


def thumb(*halfwords):
    return struct.pack(f'<{len(halfwords)}H', *halfwords)


def image(parts, variables=()):
    """A cartridge with these {offset: bytes}, whose start-up code copies `variables` (words) to 0x02000000."""
    data = bytearray(0x4000)
    data[:4] = arm(0xea000000 | (START-8)//4)
    size = 4*len(variables)
    # ldr r0, =source; mov r1, #0x02000000; ldr r3, =end; loop: cmp r1, r3; ldrlo r2, [r0], #4; strlo r2, [r1], #4
    data[START:START+0x2c] = arm(0xe59f0018, 0xe3a01402, 0xe59f3014, 0xe1510003, 0x34902004, 0x34812004, 0x3afffffb,
                                 0xe12fff1e, ROM+VARIABLES, RAM+size, 0)
    data[VARIABLES:VARIABLES+size] = arm(*variables)
    for at, part in parts.items():
        data[at:at+len(part)] = part
    return bytes(data)


def reader(area, change=0x3001, name=ROM+DATA, load=0x880b):
    """A function that copies halfwords from `name` through the pointer variable at `area`, with `change` added."""
    # push {lr}; ldr r1, =name; ldr r2, =variable; ldr r2, [r2]; ldr r4, =change; loop: ldrh r3, [r1]; adds r3, r3, r4
    # (or nothing); strh r3, [r2]; adds r1, #2; adds r2, #2; subs r0, #1; bne loop; pop {pc}
    return thumb(PUSH, 0x4907, 0x4a07, 0x6812, 0x4c07, load, 0x191b if change else 0x46c0, 0x8013, 0x3102, 0x3202,
                 0x3801, 0xd1f8, POP, 0, 0, 0)+arm(name, area, change)


def used(data):
    return uses.regions(data, [], startup.Memory(data))


def screen(*rows):
    return struct.pack(f'<{len(rows)}H', *rows)


MAP = screen(*range(1, 33))
VIDEO = (0x06000000, 0x05000000, 0x07000000)


def test_the_start_up_code_says_which_bytes_are_variables():
    data = image({}, (1, 2, 3))
    assert startup.copies(data) == [(VARIABLES, RAM, 12)]
    memory = startup.Memory(data)
    assert [memory.offset(at) for at in (RAM-1, RAM, RAM+11, RAM+12)] == [None, VARIABLES, VARIABLES+11, None]
    region, = startup.regions(memory)
    assert (region['offset'], region['size'], region['confidence']) == (VARIABLES, 12, 'validated')


@pytest.mark.parametrize('at, word', [
    (0, 0),  # nothing branches to it
    (START+0xc, 0xe1a00000),  # no end to compare with
    (START+0x24, RAM-4),  # an end before the start
    (START+0x24, RAM+0x3000),  # more than the cartridge holds
    (START+0x20, 0x04000000),  # a source outside the cartridge
])
def test_start_up_code_that_does_not_state_a_copy_is_refused(at, word):
    data = bytearray(image({}, (1, 2, 3)))
    data[at:at+4] = arm(word)
    assert startup.copies(bytes(data)) == []


def test_a_table_is_what_its_values_are_used_for_through_a_pointer_variable():
    for n, (change, layout) in enumerate(((0x3001, uses.MAP), (0, 'gba-copied-palette'), (0x3001, uses.SPRITES))):
        found, = used(image({CODE: reader(RAM+4*n, change), DATA: MAP, DATA+64: b'\1'}, (*VIDEO, ROM+DATA+64)))
        assert (found['offset'], found['size'], found['layout'], found['confidence']) == (DATA, 64, layout, 'tentative')
    # The same values, only read: the code says no more than how wide they are.
    found, = used(image({CODE: reader(RAM+0x100), DATA: MAP}, (*VIDEO, ROM+DATA+64)))
    assert found['layout'] == uses.TABLE and '16-bit' in found['label']


def test_a_table_given_to_another_function_on_the_stack_is_followed():
    # push {lr}; sub sp, #4; ldr r0, =map; str r0, [sp]; bl drawer; add sp, #4; pop {pc}
    caller = thumb(PUSH, 0xb081, 0x4802, 0x9000, 0xf000, 0xf87a, 0xb001, POP, 0, 0)
    caller = caller[:16]+arm(ROM+DATA)
    # push {lr}; ldr r1, [sp, #4]; ldr r2, =variable; ldr r2, [r2]; ldrh r3, [r1]; adds r3, #7; strh r3, [r2]; pop {pc}
    drawer = thumb(PUSH, 0x9901, 0x4a02, 0x6812, 0x880b, 0x3307, 0x8013, POP)+arm(RAM)
    found, = used(image({CODE: caller, CODE+0x100: drawer, DATA: MAP}, (*VIDEO, ROM+DATA+64)))
    assert (found['offset'], found['layout']) == (DATA, uses.MAP) and hex(CODE+0x100) in found['reason']


def test_what_is_not_a_table_of_its_own_is_left_alone():
    variables = (*VIDEO, ROM+DATA+64)
    code = reader(RAM)
    # Each of these is found when its bytes are a table's.
    for load, offset in ((0x880b, 0), (0x780b, 0), (0x680b, 0x100)):
        assert used(image({CODE: reader(RAM+offset, load=load), DATA: MAP}, variables))
    assert used(image({CODE: code}, variables)) == []  # one value over and over
    data = image({CODE: code, DATA: MAP}, variables)
    assert uses.regions(data, [(DATA, DATA+64)], startup.Memory(data)) == []  # already known
    # Text the code reads a byte at a time, and instructions it copies a word at a time.
    assert used(image({CODE: reader(RAM, load=0x780b), DATA: b'PRESS START\0'+bytes(range(1, 53))}, variables)) == []
    routine = arm(*(0xe1a00000+n for n in range(16)))
    assert used(image({CODE: reader(RAM+0x100, load=0x680b), DATA: routine}, variables)) == []
    # The cartridge header is not a table, whatever reads it.
    assert used(image({CODE: reader(RAM, name=ROM+4)}, variables)) == []


def test_a_map_begins_where_its_tiles_are_numbered_from():
    rows = screen(0, *range(1, 24))
    data = screen(0x7e, 0x7e, 0, 0x7e)+rows+MAP
    assert screen_maps.begins(data, 8+len(rows), 0) == 8
    assert screen_maps.begins(data, 8+len(rows), 20) == 20  # not into what is known
    assert screen_maps.begins(screen(5, 9, 3, 7, 1, 8, 2, 6, 4, 9)+MAP, 20, 0) == 20
    # The code draws the map from its second row on; the first is still part of it.
    variables = (*VIDEO, ROM+DATA+64, ROM+DATA-0x100)
    found, = used(image({CODE: reader(RAM), DATA-48: rows, DATA: MAP}, variables))
    assert (found['offset'], found['size']) == (DATA-48, 48+64)


def test_checksum_tables_are_found_in_both_byte_orders():
    table = crc_tables.entries(32, 0xedb88320, True)
    assert all(zlib.crc32(bytes([value])) ^ 0xff000000 == table[value ^ 0xff] for value in range(256))
    ccitt = crc_tables.entries(16, 0x1021, False)
    assert ccitt[:3] == [0, 0x1021, 0x2042]
    data = bytes(64)+struct.pack('<256I', *table)+bytes(6)+struct.pack('>256H', *ccitt)+bytes(9)
    found = crc_tables.regions(data)
    assert [(r['offset'], r['size'], r['label']) for r in found] == [
        (64, 1024, 'CRC-32 table'), (64+1024+6, 512, 'CRC-16 CCITT table')]
    broken = bytearray(data)
    broken[64+1023] ^= 1
    assert [r['offset'] for r in crc_tables.regions(bytes(broken))] == [64+1024+6]
    assert crc_tables.regions(struct.pack('<255I', *table[1:])) == []  # without its first entry


def test_the_tables_that_cheat_codes_are_encrypted_with_are_known_by_their_digest(monkeypatch):
    table = bytes(range(0x31, 0x131-0x31))+bytes(0x31*2)
    table = (table+bytes(256))[:256]
    monkeypatch.setattr(cheat_lists, 'SEED_TABLES', {0x31: (hashlib.sha256(table).hexdigest(), 'first')})
    data = image({DATA: table, CODE: arm(ROM+DATA)})
    region, = [r for r in gba.regions(data) if r.get('layout') == cheat_lists.SEEDS]
    assert (region['offset'], region['size'], region['confidence']) == (DATA, 256, 'validated')
    assert cheat_lists.seed_tables(data, [DATA+1, CODE, len(data)]) == []
