"""Cria /opt/olt-c300-re/appver_patched com patches PowerPC cirúrgicos e testa no container Docker."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

LOAD_VADDR = 0x10000000
PPC_RET0 = bytes.fromhex("386000004e800020")  # li r3, 0 ; blr

PATCHES: list[tuple[str, int, bytes]] = [
    ("bspMemMmapInit", 0x143206DC, PPC_RET0),
    ("pciPrintAll", 0x143314CC, PPC_RET0),
]


def main() -> None:
    src = Path("/opt/olt-c300-re/appver")
    dst = Path("/opt/olt-c300-re/appver_patched")
    shutil.copyfile(src, dst)
    dst.chmod(0o755)

    with dst.open("r+b") as f:
        for name, vaddr, code in PATCHES:
            off = vaddr - LOAD_VADDR
            f.seek(off)
            orig = f.read(len(code))
            f.seek(off)
            f.write(code)
            print(f"[PATCH] {name} @ 0x{vaddr:08x} (off=0x{off:x}): {orig.hex()} -> {code.hex()}")

    inner = Path("/opt/olt-c300-re/inner_patched.sh")
    inner.write_text(
        """#!/bin/sh
mkdir -p /flash /flash/img /flash/cfg /flash/data /system/img /system/data /var/run
timeout 8 /usr/bin/qemu-ppc-static -cpu e500v2 /bin/appver > /tmp/out 2> /tmp/err
echo "RC=$?"
echo "=== STDOUT (first 120 lines) ==="
head -n 120 /tmp/out
echo "=== STDERR (first 40 lines) ==="
head -n 40 /tmp/err
""",
        encoding="utf-8",
    )
    inner.chmod(0o755)

    cmd = [
        "docker", "run", "--rm",
        "--cap-add=SYS_NICE", "--cap-add=NET_ADMIN",
        "--name", "zte-patched-test",
        "-v", "/usr/bin/qemu-ppc-static:/usr/bin/qemu-ppc-static:ro",
        "-v", "/opt/olt-c300-re/appver_patched:/bin/appver:ro",
        "-v", "/opt/olt-c300-re/oam.dat:/system/cfg/oam.dat:ro",
        "-v", "/opt/olt-c300-re/inner_patched.sh:/inner.sh:ro",
        "alpine:latest", "sh", "/inner.sh",
    ]
    subprocess.run(cmd, check=False)


if __name__ == "__main__":
    main()
