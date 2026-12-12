"""A small QR code maker (byte mode, versions 1 to 10), for pairing a phone (jarvis/companion.py).

Written here rather than installed: it is about 150 lines and needs nothing else. It follows the QR
standard (ISO/IEC 18004): data in byte mode, Reed-Solomon error correction, the eight masks scored by
the standard's penalty rules. tests/test_qr.py reads the codes back with OpenCV's QR reader.

  matrix(text) -> list of rows of bools (True = dark)
  svg(text)    -> an <svg> with a 4-module quiet zone
"""
from __future__ import annotations

# error correction level M (about 15% of the code can be lost): format bits, then per version 1..10
_FORMAT_M = 0
_ECC_PER_BLOCK = [0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26]
_BLOCKS = [0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5]
MAX_VERSION = 10


def _raw_modules(ver: int) -> int:
    """Modules left for data and error correction once the fixed patterns are drawn."""
    n = (16 * ver + 128) * ver + 64
    if ver >= 2:
        align = ver // 7 + 2
        n -= (25 * align - 10) * align - 55
        if ver >= 7:
            n -= 36
    return n


def _data_codewords(ver: int) -> int:
    return _raw_modules(ver) // 8 - _ECC_PER_BLOCK[ver] * _BLOCKS[ver]


def _gf_mul(x: int, y: int) -> int:
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _rs_divisor(degree: int) -> list[int]:
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(len(result)):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < len(result):
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for i, coef in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _codewords(data: bytes) -> tuple[int, list[int]]:
    """(version, all codewords in the order they're placed)."""
    for ver in range(1, MAX_VERSION + 1):
        count_bits = 8 if ver <= 9 else 16
        if 4 + count_bits + 8 * len(data) <= _data_codewords(ver) * 8:
            break
    else:
        raise ValueError("too long for a QR code here")
    bits: list[int] = []

    def put(value: int, n: int) -> None:
        bits.extend((value >> i) & 1 for i in reversed(range(n)))

    put(0b0100, 4)                                   # byte mode
    put(len(data), count_bits)
    for b in data:
        put(b, 8)
    capacity = _data_codewords(ver) * 8
    put(0, min(4, capacity - len(bits)))             # terminator
    put(0, -len(bits) % 8)
    pad = 0xEC
    while len(bits) < capacity:
        put(pad, 8)
        pad ^= 0xEC ^ 0x11
    dat = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]

    blocks_n, ecc_len = _BLOCKS[ver], _ECC_PER_BLOCK[ver]
    raw = _raw_modules(ver) // 8
    short_n = blocks_n - raw % blocks_n
    short_len = raw // blocks_n
    div = _rs_divisor(ecc_len)
    blocks, k = [], 0
    for i in range(blocks_n):
        take = short_len - ecc_len + (0 if i < short_n else 1)
        block = dat[k:k + take]
        k += take
        ecc = _rs_remainder(block, div)
        if i < short_n:
            block.append(0)
        blocks.append(block + ecc)
    out = []
    for i in range(len(blocks[0])):
        for j, block in enumerate(blocks):
            if i != short_len - ecc_len or j >= short_n:
                out.append(block[i])
    return ver, out


def _mask(m: int, x: int, y: int) -> bool:
    return [(x + y) % 2 == 0, y % 2 == 0, x % 3 == 0, (x + y) % 3 == 0, (x // 3 + y // 2) % 2 == 0,
            x * y % 2 + x * y % 3 == 0, (x * y % 2 + x * y % 3) % 2 == 0,
            ((x + y) % 2 + x * y % 3) % 2 == 0][m]


def _penalty(g: list[list[bool]]) -> int:
    size, score = len(g), 0
    lines = g + [list(col) for col in zip(*g)]
    finder = [True, False, True, True, True, False, True]
    for line in lines:
        run = 1
        for i in range(1, size + 1):                 # rule 1: runs of five or more
            if i < size and line[i] == line[i - 1]:
                run += 1
            else:
                if run >= 5:
                    score += run - 2
                run = 1
        for i in range(size - 6):                    # rule 3: finder-like patterns with light space
            if line[i:i + 7] == finder:
                before = line[max(0, i - 4):i]
                after = line[i + 7:i + 11]
                if (len(before) == 4 or i - 4 < 0) and not any(before) or not any(after) and (len(after) == 4 or i + 11 > size):
                    score += 40
    for y in range(size - 1):                        # rule 2: 2x2 blocks of one colour
        for x in range(size - 1):
            if g[y][x] == g[y][x + 1] == g[y + 1][x] == g[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, g))                          # rule 4: balance of dark and light
    total = size * size
    score += (abs(dark * 20 - total * 10) + total - 1) // total * 10 - 10 if dark * 20 != total * 10 else 0
    return score


def matrix(text: str) -> list[list[bool]]:
    ver, data = _codewords(text.encode("utf-8"))
    size = ver * 4 + 17
    grid = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def setf(x: int, y: int, dark: bool) -> None:
        grid[y][x] = dark
        fixed[y][x] = True

    for i in range(size):                            # timing lines
        setf(6, i, i % 2 == 0)
        setf(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):     # finders and their separators
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                x, y = cx + dx, cy + dy
                if 0 <= x < size and 0 <= y < size:
                    setf(x, y, max(abs(dx), abs(dy)) not in (2, 4))
    if ver >= 2:                                     # alignment patterns
        n = ver // 7 + 2
        step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
        pos = list(reversed([size - 7 - i * step for i in range(n - 1)] + [6]))
        for i, py in enumerate(pos):
            for j, px in enumerate(pos):
                if (i, j) in ((0, 0), (0, n - 1), (n - 1, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        setf(px + dx, py + dy, max(abs(dx), abs(dy)) != 1)

    def format_bits(mask: int) -> None:
        d = _FORMAT_M << 3 | mask
        rem = d
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = (d << 10 | rem) ^ 0x5412
        bit = lambda i: (bits >> i) & 1 == 1
        for i in range(6):
            setf(8, i, bit(i))
        setf(8, 7, bit(6))
        setf(8, 8, bit(7))
        setf(7, 8, bit(8))
        for i in range(9, 15):
            setf(14 - i, 8, bit(i))
        for i in range(8):
            setf(size - 1 - i, 8, bit(i))
        for i in range(8, 15):
            setf(8, size - 15 + i, bit(i))
        setf(8, size - 8, True)

    format_bits(0)                                   # reserve the format areas before placing data
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        bits = ver << 12 | rem
        for i in range(18):
            a, b = size - 11 + i % 3, i // 3
            setf(a, b, (bits >> i) & 1 == 1)
            setf(b, a, (bits >> i) & 1 == 1)

    i, right = 0, size - 1                           # the data, in the zigzag order
    while right >= 1:
        if right == 6:
            right = 5
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if ((right + 1) & 2) == 0 else vert
                if not fixed[y][x] and i < len(data) * 8:
                    grid[y][x] = (data[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
        right -= 2

    best, best_score, base = None, None, [row[:] for row in grid]
    for m in range(8):                               # try each mask; keep the one the rules score best
        for y in range(size):
            for x in range(size):
                grid[y][x] = base[y][x] ^ (not fixed[y][x] and _mask(m, x, y))
        format_bits(m)
        s = _penalty(grid)
        if best_score is None or s < best_score:
            best, best_score = [r[:] for r in grid], s
    return best


def svg(text: str, scale: int = 6) -> str:
    g = matrix(text)
    n = len(g) + 8
    path = "".join(f"M{x + 4},{y + 4}h1v1h-1z" for y, row in enumerate(g) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n} {n}" width="{n * scale}" '
            f'height="{n * scale}" shape-rendering="crispEdges"><rect width="{n}" height="{n}" fill="#fff"/>'
            f'<path d="{path}" fill="#000"/></svg>')
