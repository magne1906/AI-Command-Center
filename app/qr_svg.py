"""Pure-Python ISO/IEC 18004 QR Code SVG generator (Versions 1..10, ECC Level L, Byte mode).
Generates scannable vector QR codes 100% offline without leaking URLs or tokens to external APIs.
"""
from __future__ import annotations
from .i18n import tr

# Version 1..10 parameters for Error Correction Level L:
# (total_codewords, ec_codewords_per_block, num_blocks_group1, data_cw_group1, num_blocks_group2, data_cw_group2)
_VERSION_L_SPECS: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (26, 7, 1, 19, 0, 0),
    2: (44, 10, 1, 34, 0, 0),
    3: (70, 15, 1, 55, 0, 0),
    4: (100, 20, 1, 80, 0, 0),
    5: (134, 26, 1, 108, 0, 0),
    6: (172, 18, 2, 68, 0, 0),
    7: (196, 20, 2, 78, 0, 0),
    8: (242, 24, 2, 97, 0, 0),
    9: (292, 30, 2, 116, 0, 0),
    10: (346, 18, 2, 68, 2, 69),
}

_ALIGNMENT_POSITIONS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# GF(256) tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_val = 1
for _i in range(255):
    _GF_EXP[_i] = _val
    _GF_LOG[_val] = _i
    _val <<= 1
    if _val & 0x100:
        _val ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        root = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            next_poly[j] ^= coeff
            next_poly[j + 1] ^= _gf_mul(coeff, root)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = _rs_generator_poly(degree)
    rem = [0] * degree
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        if factor != 0:
            for j in range(degree):
                rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _pick_version(payload_len: int) -> int:
    for ver in range(1, 11):
        _, _, b1, d1, b2, d2 = _VERSION_L_SPECS[ver]
        total_data_cw = b1 * d1 + b2 * d2
        len_bits = 8 if ver <= 9 else 16
        # 4 bits mode indicator + len_bits character count
        overhead_bytes = (4 + len_bits + 7) // 8
        if payload_len + overhead_bytes <= total_data_cw:
            return ver
    raise ValueError(tr("The text is too long for a compact QR code (>270 bytes)."))


def _encode_codewords(payload: bytes, ver: int) -> list[int]:
    _, ec_len, b1, d1, b2, d2 = _VERSION_L_SPECS[ver]
    total_data_cw = b1 * d1 + b2 * d2

    bits: list[int] = []

    def append_bits(val: int, length: int) -> None:
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    # Byte mode = 0100
    append_bits(0b0100, 4)
    append_bits(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        append_bits(b, 8)

    # Terminator up to 4 zero bits
    max_bits = total_data_cw * 8
    append_bits(0, min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)

    data_bytes = []
    for i in range(0, len(bits), 8):
        byte_val = 0
        for bit in bits[i : i + 8]:
            byte_val = (byte_val << 1) | bit
        data_bytes.append(byte_val)

    pad_seq = (0xEC, 0x11)
    pad_idx = 0
    while len(data_bytes) < total_data_cw:
        data_bytes.append(pad_seq[pad_idx % 2])
        pad_idx += 1

    # Split into blocks and compute Reed-Solomon EC
    blocks_data: list[list[int]] = []
    blocks_ec: list[list[int]] = []
    offset = 0
    for _ in range(b1):
        blk = data_bytes[offset : offset + d1]
        offset += d1
        blocks_data.append(blk)
        blocks_ec.append(_rs_remainder(blk, ec_len))
    for _ in range(b2):
        blk = data_bytes[offset : offset + d2]
        offset += d2
        blocks_data.append(blk)
        blocks_ec.append(_rs_remainder(blk, ec_len))

    # Interleave data codewords, then EC codewords
    interleaved: list[int] = []
    max_d = max(d1, d2)
    for col in range(max_d):
        for blk in blocks_data:
            if col < len(blk):
                interleaved.append(blk[col])
    for col in range(ec_len):
        for ec in blocks_ec:
            interleaved.append(ec[col])
    return interleaved


def _place_finder(modules: list[list[int]], is_func: list[list[bool]], row: int, col: int) -> None:
    size = len(modules)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = row + dr, col + dc
            if 0 <= r < size and 0 <= c < size:
                in_outer = 0 <= dr <= 6 and 0 <= dc <= 6 and (dr in (0, 6) or dc in (0, 6))
                in_inner = 2 <= dr <= 4 and 2 <= dc <= 4
                modules[r][c] = 1 if (in_outer or in_inner) else 0
                is_func[r][c] = True


def _place_alignment(modules: list[list[int]], is_func: list[list[bool]], row: int, col: int) -> None:
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            r, c = row + dr, col + dc
            dist = max(abs(dr), abs(dc))
            modules[r][c] = 1 if dist != 1 else 0
            is_func[r][c] = True


def _draw_format_bits(modules: list[list[int]], is_func: list[list[bool]], mask: int) -> None:
    size = len(modules)
    # ECC Level L = 01
    data = (0b01 << 3) | mask
    rem = data
    for _ in range(10):
        rem = (rem << 1) ^ ((rem >> 9) * 0x537)
    bits = ((data << 10) | rem) ^ 0x5412

    def bit_at(i: int) -> int:
        return (bits >> i) & 1

    # Top-left copy (bit 0 = LSB at (0,8), bit 14 = MSB at (8,0))
    for i in range(6):
        modules[i][8] = bit_at(i)
        is_func[i][8] = True
    modules[7][8] = bit_at(6)
    is_func[7][8] = True
    modules[8][8] = bit_at(7)
    is_func[8][8] = True
    modules[8][7] = bit_at(8)
    is_func[8][7] = True
    for i in range(9, 15):
        modules[8][14 - i] = bit_at(i)
        is_func[8][14 - i] = True

    # Top-right & Bottom-left
    for i in range(8):
        modules[8][size - 1 - i] = bit_at(i)
        is_func[8][size - 1 - i] = True
    for i in range(8, 15):
        modules[size - 15 + i][8] = bit_at(i)
        is_func[size - 15 + i][8] = True

    # Dark module
    modules[size - 8][8] = 1
    is_func[size - 8][8] = True


def _draw_version_bits(modules: list[list[int]], is_func: list[list[bool]], ver: int) -> None:
    if ver < 7:
        return
    size = len(modules)
    rem = ver
    for _ in range(12):
        rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
    bits = (ver << 12) | rem
    for i in range(18):
        val = (bits >> i) & 1
        a = size - 11 + (i % 3)
        b = i // 3
        modules[b][a] = val
        is_func[b][a] = True
        modules[a][b] = val
        is_func[a][b] = True


def _mask_bit(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return (r * c) % 2 + (r * c) % 3 == 0
    if mask == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


def _penalty_score(modules: list[list[int]]) -> int:
    size = len(modules)
    score = 0
    # Consecutive runs in rows & cols
    for r in range(size):
        run_color = modules[r][0]
        run_len = 1
        for c in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
                if run_len == 5:
                    score += 3
                elif run_len > 5:
                    score += 1
            else:
                run_color = modules[r][c]
                run_len = 1
    for c in range(size):
        run_color = modules[0][c]
        run_len = 1
        for r in range(1, size):
            if modules[r][c] == run_color:
                run_len += 1
                if run_len == 5:
                    score += 3
                elif run_len > 5:
                    score += 1
            else:
                run_color = modules[r][c]
                run_len = 1
    # 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            color = modules[r][c]
            if color == modules[r][c + 1] == modules[r + 1][c] == modules[r + 1][c + 1]:
                score += 3
    return score


def build_qr_matrix(text: str) -> list[list[int]]:
    payload = text.encode("utf-8")
    ver = _pick_version(len(payload))
    codewords = _encode_codewords(payload, ver)
    size = ver * 4 + 17

    base_mod = [[0] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    _place_finder(base_mod, is_func, 0, 0)
    _place_finder(base_mod, is_func, 0, size - 7)
    _place_finder(base_mod, is_func, size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        base_mod[6][i] = 1 if i % 2 == 0 else 0
        is_func[6][i] = True
        base_mod[i][6] = 1 if i % 2 == 0 else 0
        is_func[i][6] = True

    # Alignment patterns
    coords = _ALIGNMENT_POSITIONS[ver]
    for r in coords:
        for c in coords:
            if (r == 6 and c == 6) or (r == 6 and c == size - 7) or (r == size - 7 and c == 6):
                continue
            _place_alignment(base_mod, is_func, r, c)

    # Reserve format & version areas
    _draw_format_bits(base_mod, is_func, 0)
    _draw_version_bits(base_mod, is_func, ver)

    # Zigzag data placement
    data_bits: list[int] = []
    for cw in codewords:
        for i in range(7, -1, -1):
            data_bits.append((cw >> i) & 1)

    bit_idx = 0
    right = size - 1
    vert = 0
    while right >= 1:
        if right == 6:
            right = 5
        upward = (vert % 2) == 0
        row_iter = range(size - 1, -1, -1) if upward else range(size)
        for r in row_iter:
            for j in range(2):
                c = right - j
                if not is_func[r][c]:
                    if bit_idx < len(data_bits):
                        base_mod[r][c] = data_bits[bit_idx]
                        bit_idx += 1
                    else:
                        base_mod[r][c] = 0
        right -= 2
        vert += 1

    # Pick best mask (0..7)
    best_matrix = base_mod
    best_score = 10**9
    for mask in range(8):
        cand = [row[:] for row in base_mod]
        for r in range(size):
            for c in range(size):
                if not is_func[r][c] and _mask_bit(mask, r, c):
                    cand[r][c] ^= 1
        _draw_format_bits(cand, [row[:] for row in is_func], mask)
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_matrix = cand
    return best_matrix


def generate_qr_svg(text: str, border: int = 3) -> str:
    matrix = build_qr_matrix(text)
    size = len(matrix)
    dim = size + border * 2
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" shape-rendering="crispEdges" width="180" height="180">',
        f'<rect width="{dim}" height="{dim}" fill="#ffffff" rx="2"/>',
        '<path fill="#0b0f17" d="',
    ]
    path_cmds: list[str] = []
    for r, row in enumerate(matrix):
        y = r + border
        for c, val in enumerate(row):
            if val:
                x = c + border
                path_cmds.append(f"M{x},{y}h1v1h-1z")
    parts.append("".join(path_cmds))
    parts.append('"/></svg>')
    return "".join(parts)
