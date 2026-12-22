"""Auto-stubber iterativo para ZTE appver (PowerPC e500v2) em container Docker isolado.

A cada SIGSEGV em função de acesso a hardware físico (BSP/GPIO/PCI/CPLD/FPGA/BDE),
aplica `li r3, 0; blr` no início da função em `appver_patched` e testa o próximo estágio de boot.
"""

from __future__ import annotations

import bisect
import shutil
import socket
import subprocess
import time
from pathlib import Path

APPVER = Path("/opt/olt-c300-re/appver")
PATCHED = Path("/opt/olt-c300-re/appver_patched")
LOAD_VADDR = 0x10000000
PPC_RET0 = bytes.fromhex("386000004e800020")  # li r3, 0 ; blr

INITIAL_PATCHES: list[tuple[str, int]] = [
    ("bspMemMmapInit", 0x143206DC),
    ("pciPrintAll", 0x143314CC),
    ("gpioLineCfg", 0x143202E0),
]


def load_symbols() -> tuple[list[int], list[str]]:
    out = subprocess.check_output(["nm", "-n", str(APPVER)], text=True, errors="ignore")
    addrs, names = [], []
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3 and p[1] in ("T", "t"):
            addrs.append(int(p[0], 16))
            names.append(p[2])
    return addrs, names


def resolve_fn(addrs: list[int], names: list[str], pc: int) -> tuple[str, int]:
    idx = bisect.bisect_right(addrs, pc) - 1
    if idx < 0:
        return ("<unknown>", 0)
    return (names[idx], addrs[idx])


def apply_patch(vaddr: int) -> None:
    off = vaddr - LOAD_VADDR
    with PATCHED.open("r+b") as f:
        f.seek(off)
        f.write(PPC_RET0)


def rsp_cmd(sock: socket.socket, body: str) -> str:
    csum = sum(body.encode()) & 0xFF
    sock.sendall(f"${body}#{csum:02x}".encode())
    buf = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if b"#" in buf:
            idx = buf.index(b"#")
            if len(buf) >= idx + 3:
                sock.sendall(b"+")
                break
    s = buf.decode("ascii", errors="ignore")
    st = s.find("$")
    en = s.find("#", st + 1)
    return s[st + 1 : en] if st != -1 and en != -1 else s


def run_once(addrs: list[int], names: list[str], timeout_s: float = 6.0) -> tuple[str, int, str, str]:
    inner = Path("/opt/olt-c300-re/inner_gdb.sh")
    inner.write_text(
        """#!/bin/sh
mkdir -p /flash /flash/img /flash/cfg /flash/data /system/img /system/data /var/run
exec /usr/bin/qemu-ppc-static -cpu e500v2 -g 12345 /bin/appver
""",
        encoding="utf-8",
    )
    inner.chmod(0o755)

    proc = subprocess.Popen(
        [
            "docker", "run", "--rm",
            "-p", "127.0.0.1:12345:12345",
            "--cap-add=SYS_NICE", "--cap-add=NET_ADMIN",
            "--name", "zte-auto",
            "-v", "/usr/bin/qemu-ppc-static:/usr/bin/qemu-ppc-static:ro",
            "-v", "/opt/olt-c300-re/appver_patched:/bin/appver:ro",
            "-v", "/opt/olt-c300-re/oam.dat:/system/cfg/oam.dat:ro",
            "-v", "/opt/olt-c300-re/inner_gdb.sh:/inner.sh:ro",
            "alpine:latest", "sh", "/inner.sh",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        for _ in range(30):
            try:
                sock.connect(("127.0.0.1", 12345))
                break
            except OSError:
                time.sleep(0.15)
        else:
            return ("NO_GDB", 0, "", "")

        try:
            stop = rsp_cmd(sock, "c")
        except socket.timeout:
            sock.close()
            subprocess.run(["docker", "rm", "-f", "zte-auto"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            out, err = proc.communicate(timeout=5)
            return ("RUNNING_NO_CRASH", 0, out, err)

        pc_hex = rsp_cmd(sock, "p40")
        pc = int(pc_hex[:8], 16) if (pc_hex and not pc_hex.startswith("E")) else 0
        sock.close()
        subprocess.run(["docker", "rm", "-f", "zte-auto"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        out, err = proc.communicate(timeout=5)
        return (stop[:16], pc, out, err)
    finally:
        subprocess.run(["docker", "rm", "-f", "zte-auto"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    addrs, names = load_symbols()
    shutil.copyfile(APPVER, PATCHED)
    PATCHED.chmod(0o755)

    patched_addrs: set[int] = set()
    for fn, addr in INITIAL_PATCHES:
        apply_patch(addr)
        patched_addrs.add(addr)
        print(f"[INIT PATCH] {fn} @ 0x{addr:08x}", flush=True)

    for step in range(1, 21):
        status, pc, out, _ = run_once(addrs, names, timeout_s=6.0)
        if status == "RUNNING_NO_CRASH":
            print(f"\n[STEP {step}] *** RODANDO SEM CRASH POR 6s!! ***", flush=True)
            print("=== STDOUT ===\n" + out[:2500], flush=True)
            break
        fn, faddr = resolve_fn(addrs, names, pc)
        out_oneline = " | ".join(l.strip() for l in out.splitlines() if l.strip())[-140:]
        print(f"[STEP {step:02d}] {status} @ 0x{pc:08x} -> {fn} (0x{faddr:08x}) | out: {out_oneline}", flush=True)
        if faddr == 0 or faddr in patched_addrs:
            print(f"  [STOP] Não foi possível avançar mais em {fn} (0x{faddr:08x}).", flush=True)
            break
        apply_patch(faddr)
        patched_addrs.add(faddr)


if __name__ == "__main__":
    main()
