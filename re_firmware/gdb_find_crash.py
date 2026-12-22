"""Conecta no gdbstub do qemu-ppc-static (-g 1234), espera o SIGSEGV e imprime NIP, LR e o nome exato da função."""

from __future__ import annotations

import bisect
import socket
import subprocess
import time
from pathlib import Path

APPVER = Path("/opt/olt-c300-re/appver")


def load_symbols() -> tuple[list[int], list[str]]:
    out = subprocess.check_output(["nm", "-n", str(APPVER)], text=True, errors="ignore")
    addrs, names = [], []
    for line in out.splitlines():
        p = line.split()
        if len(p) == 3 and p[1] in ("T", "t"):
            addrs.append(int(p[0], 16))
            names.append(p[2])
    return addrs, names


def resolve(addrs: list[int], names: list[str], pc: int) -> str:
    idx = bisect.bisect_right(addrs, pc) - 1
    if idx < 0:
        return f"0x{pc:08x} (<unknown>)"
    return f"0x{pc:08x} ({names[idx]}+0x{pc - addrs[idx]:x} @ 0x{addrs[idx]:08x})"


def rsp_cmd(sock: socket.socket, body: str) -> str:
    csum = sum(body.encode()) & 0xFF
    pkt = f"${body}#{csum:02x}".encode()
    sock.sendall(pkt)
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
    start = s.find("$")
    end = s.find("#", start + 1)
    return s[start + 1 : end] if start != -1 and end != -1 else s


def main() -> None:
    addrs, names = load_symbols()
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
            "docker", "run", "--rm", "--network=host",
            "--cap-add=SYS_NICE", "--cap-add=NET_ADMIN",
            "--name", "zte-gdb",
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
        sock.settimeout(12)
        for _ in range(30):
            try:
                sock.connect(("127.0.0.1", 12345))
                break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("Não conectou no gdbstub 12345")

        # Continue until signal
        stop = rsp_cmd(sock, "c")
        print("STOP_REPLY:", stop[:120])

        # Read general registers ('g'): PPC32 has r0..r31 (32*4), f0..f31 (32*8), pc (4), msr (4), cr (4), lr (4)
        # Better: query pc (reg 64 = 0x40) and lr (reg 67 = 0x43) directly via 'p40' and 'p43'
        pc_hex = rsp_cmd(sock, "p40")
        lr_hex = rsp_cmd(sock, "p43")
        r3_hex = rsp_cmd(sock, "p3")
        print("RAW PC:", pc_hex, "| LR:", lr_hex, "| R3:", r3_hex)
        if pc_hex and not pc_hex.startswith("E"):
            pc = int(pc_hex[:8], 16)
            print("CRASH PC :", resolve(addrs, names, pc))
        if lr_hex and not lr_hex.startswith("E"):
            lr = int(lr_hex[:8], 16)
            print("CALLER LR:", resolve(addrs, names, lr))
        sock.close()
    finally:
        subprocess.run(["docker", "rm", "-f", "zte-gdb"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        out, err = proc.communicate(timeout=5)
        if out.strip():
            print("=== STDOUT ===\n" + out[:1000])


if __name__ == "__main__":
    main()
