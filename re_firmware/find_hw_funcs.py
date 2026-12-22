"""Localiza no ELF PowerPC `appver` (NOT STRIPPED) as funções que referenciam strings de hardware."""

from __future__ import annotations

import bisect
import struct
import subprocess
from pathlib import Path

APPVER = Path("/opt/olt-c300-re/appver")
LOAD_VADDR = 0x10000000  # Segment 0: offset 0x0 -> vaddr 0x10000000


def load_symbols() -> tuple[list[int], list[str]]:
    out = subprocess.check_output(["nm", "-n", str(APPVER)], text=True, errors="ignore")
    addrs: list[int] = []
    names: list[str] = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] in ("T", "t"):
            addrs.append(int(parts[0], 16))
            names.append(parts[2])
    return addrs, names


def addr_to_func(addrs: list[int], names: list[str], vaddr: int) -> tuple[str, int]:
    idx = bisect.bisect_right(addrs, vaddr) - 1
    if idx < 0:
        return ("<unknown>", 0)
    return (names[idx], addrs[idx])


def find_ppc_string_xrefs(data: bytes, target_vaddr: int, text_end: int) -> list[int]:
    """Find PowerPC lis rD, hi16 followed within 6 instructions by addi/ori rA, rD, lo16."""
    lo16 = target_vaddr & 0xFFFF
    hi16_signed = ((target_vaddr >> 16) + (1 if lo16 >= 0x8000 else 0)) & 0xFFFF
    hi16_unsigned = (target_vaddr >> 16) & 0xFFFF
    hits: list[int] = []

    # Scan .text in 4-byte steps
    mv = memoryview(data)[:text_end]
    for off in range(0, text_end - 24, 4):
        insn = struct.unpack_from(">I", mv, off)[0]
        # lis rD, imm => opcode 15 (0x3c000000), rA == 0
        if (insn & 0xFC1F0000) == 0x3C000000:
            imm = insn & 0xFFFF
            if imm == hi16_signed or imm == hi16_unsigned:
                reg = (insn >> 21) & 0x1F
                # Look ahead up to 6 instructions for addi (opcode 14) or ori (opcode 24) using reg + lo16
                for j in range(4, 28, 4):
                    i2 = struct.unpack_from(">I", mv, off + j)[0]
                    op2 = i2 >> 26
                    if (op2 == 14 and imm == hi16_signed) or (op2 == 24 and imm == hi16_unsigned):
                        ra = (i2 >> 16) & 0x1F
                        if ra == reg and (i2 & 0xFFFF) == lo16:
                            hits.append(LOAD_VADDR + off)
                            break
    return hits


def main() -> None:
    data = APPVER.read_bytes()
    # Find end of .text via readelf
    sec_out = subprocess.check_output(["readelf", "-S", str(APPVER)], text=True)
    text_end = 0x5500000
    for line in sec_out.splitlines():
        if " .text " in line:
            toks = line.split()
            idx = toks.index(".text")
            off = int(toks[idx + 3], 16)
            sz = int(toks[idx + 4], 16)
            text_end = off + sz
            print(f".text: off=0x{off:x} size=0x{sz:x} end=0x{text_end:x}")
            break

    addrs, names = load_symbols()
    print(f"Loaded {len(addrs)} text symbols.")

    targets = [
        b"open device /dev/cachedmem error",
        b"open device /dev/mem error",
        b"Scanning function 0 of PCI busses",
        b"/dev/cachedmem",
    ]
    for s in targets:
        pos = data.find(s)
        if pos == -1:
            print(f"[MISS] {s!r}")
            continue
        vaddr = LOAD_VADDR + pos
        xrefs = find_ppc_string_xrefs(data, vaddr, text_end)
        print(f"\n[STR] {s.decode()} @ vaddr=0x{vaddr:08x} (file_off=0x{pos:x})")
        for x in xrefs:
            fn, faddr = addr_to_func(addrs, names, x)
            print(f"  xref 0x{x:08x} -> {fn} @ 0x{faddr:08x} (file_off=0x{faddr - LOAD_VADDR:x})")


if __name__ == "__main__":
    main()
