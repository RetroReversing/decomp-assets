"""Files a cartridge streams in whole 64 KiB pages, named by lists of their ROM addresses.

An N64 platform game loads each part of a level from a manifest of page addresses (0x00B30000, 0x00B40000, ...)
mixed with load commands. No word of it rises strictly for long enough to be read as an offset table, so the pages
no other recogniser knows showed as megabytes of unknown bytes."""
import bisect
import re

PAGE = 0x10000
LONG_RUN = 16  # consecutive pages that only a list of pages would hold
MIN_LONG_RUNS = 4
MIN_RUN = 4  # once the cartridge is known to list its pages, shorter lists count too


def regions(image, *, known=(), check=lambda: None, **kwargs):
    limit = len(image)
    runs = []
    end = 0
    # A word-aligned word whose low half is zero: the only ones that can start a run.
    for match in re.finditer(rb'(?=\x00[\x00-\xff]\x00\x00)', image):
        at = match.start()
        if at % 4 or at < end:
            continue
        first = int.from_bytes(image[at:at+4], 'big')
        if not PAGE <= first < limit:
            continue
        count = 1
        while (first+count*PAGE < limit
               and image[at+4*count:at+4*count+4] == (first+count*PAGE).to_bytes(4, 'big')):
            count += 1
        end = at+4*count
        if count >= MIN_RUN:
            check()
            runs.append((at, first, count))
    if sum(count >= LONG_RUN for _, _, count in runs) < MIN_LONG_RUNS:
        return []
    pages = {}
    for at, first, count in runs:
        for k in range(count):
            pages.setdefault(first+k*PAGE, at+4*k)
    # The lists are part of the program, so a page that starts before the last of them is (partly) the program.
    # A page another recogniser already claims part of is left to it.
    program = max(at+4*count for at, _, count in runs)
    claimed = sorted((a['offset'], a['offset']+a['size']) for a in known if a.get('size'))
    starts, ends = [lo for lo, _ in claimed], []
    for _, hi in claimed:
        ends.append(max(ends[-1], hi) if ends else hi)

    def taken(page):
        i = bisect.bisect_left(starts, page+PAGE)
        return page < program or i and ends[i-1] > page

    return [dict(offset=page, size=min(PAGE, limit-page), kind='archive file', confidence='tentative',
                 label=f'ROM page {page//PAGE:#x}', archive_path=f'ROM pages/{page//PAGE:04x}',
                 reason=f'A list of consecutive 64 KiB page addresses names this page (first at {word:#x}). '
                        'Its format is not identified.')
            for page, word in sorted(pages.items()) if not taken(page)]
