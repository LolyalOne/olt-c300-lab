"""Continua o auto-stubber em rede bridge isolada (SEM --network=host e SEM NET_ADMIN)
com getBoardMBStatus=1 (Master) e physSlotNumber=3 (SMXA Slot 3).
"""

from __future__ import annotations

import bisect
import socket
import subprocess
import time
from pathlib import Path

APPVER = Path("/opt/olt-c300-re/appver")
PATCHED = Path("/opt/olt-c300-re/appver_patched")
LOAD_VADDR = 0x10000000
PPC_RET0 = bytes.fromhex("386000004e800020")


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


def run_once(timeout_s: float = 7.0) -> tuple[str, int, str]:
    inner = Path("/opt/olt-c300-re/inner_gdb_safe.sh")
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
            "--cap-add=SYS_NICE",
            "--name", "zte-master-loop",
            "-v", "/usr/bin/qemu-ppc-static:/usr/bin/qemu-ppc-static:ro",
            "-v", "/opt/olt-c300-re/appver_patched:/bin/appver:ro",
            "-v", "/opt/olt-c300-re/oam.dat:/system/cfg/oam.dat:ro",
            "-v", "/opt/olt-c300-re/inner_gdb_safe.sh:/inner.sh:ro",
            "alpine:latest", "sh", "/inner.sh",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout_s)
        for _ in range(40):
            try:
                sock.connect(("127.0.0.1", 12345))
                time.sleep(0.3)
                break
            except OSError:
                time.sleep(0.2)
        else:
            return ("NO_GDB", 0, "")

        try:
            stop = rsp_cmd(sock, "c")
        except socket.timeout:
            sock.close()
            subprocess.run(["docker", "rm", "-f", "zte-master-loop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            out, _ = proc.communicate(timeout=5)
            return ("RUNNING_NO_CRASH", 0, out)

        pc_hex = rsp_cmd(sock, "p40")
        pc = int(pc_hex[:8], 16) if (pc_hex and not pc_hex.startswith("E")) else 0
        sock.close()
        subprocess.run(["docker", "rm", "-f", "zte-master-loop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        out, _ = proc.communicate(timeout=5)
        return (stop[:16], pc, out)
    finally:
        subprocess.run(["docker", "rm", "-f", "zte-master-loop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> None:
    addrs, names = load_symbols()
    patched_addrs: set[int] = set()
    for step in range(1, 13):
        status, pc, out = run_once(timeout_s=7.0)
        if status == "RUNNING_NO_CRASH":
            print(f"\n[STEP {step:02d}] *** RODANDO SEM CRASH POR 7s!! ***", flush=True)
            print("=== STDOUT ===\n" + out[:2000], flush=True)
            break
        fn, faddr = resolve_fn(addrs, names, pc)
        tail = " | ".join(l.strip() for l in out.splitlines() if l.strip())[-120:]
        print(f"[STEP {step:02d}] {status} @ 0x{pc:08x} -> {fn} (0x{faddr:08x}) | out: {tail}", flush=True)
        if faddr == 0 or faddr in patched_addrs:
            print(f"  [STOP] Não avançou além de {fn}.", flush=True)
            break
        apply_patch(faddr)
        patched_addrs.add(faddr)


if __name__ == "__main__":
    main()
