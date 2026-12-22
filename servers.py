"""Servidores Telnet e SSH para cada instância virtual da OLT ZTE ZXA10 C300."""

from __future__ import annotations

import asyncio
from pathlib import Path

import asyncssh

from cli_engine import CLISession
from core import OLTStateStore


def _strip_telnet_iac(data: bytes) -> bytes:
    """Remove Telnet IAC negotiation bytes so netmiko/putty/telnet work cleanly."""
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        if data[i] == 255:  # IAC
            if i + 1 < n and data[i + 1] in (251, 252, 253, 254):
                i += 3
                continue
            i += 2
            continue
        out.append(data[i])
        i += 1
    return bytes(out)


async def _handle_telnet_client(store: OLTStateStore, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        banner = (
            f"\r\n************************************************\r\n"
            f"Welcome to ZXA10 C300 ({store.config.firmware_version}) Virtual OLT\r\n"
            f"************************************************\r\n\r\n"
            f"Username:"
        )
        writer.write(banner.encode("utf-8"))
        await writer.drain()

        raw_user = await asyncio.wait_for(reader.readline(), timeout=60)
        username = _strip_telnet_iac(raw_user).decode("utf-8", errors="ignore").strip()
        if not username:
            return

        writer.write(b"Password:")
        await writer.drain()
        raw_pass = await asyncio.wait_for(reader.readline(), timeout=60)
        password = _strip_telnet_iac(raw_pass).decode("utf-8", errors="ignore").strip()

        if username != store.config.username or password != store.config.password:
            writer.write(b"\r\n%Authentication failed.\r\n")
            await writer.drain()
            return

        session = CLISession(store=store)
        writer.write(f"\r\n{session.prompt}".encode("utf-8"))
        await writer.drain()

        while True:
            raw_cmd = await asyncio.wait_for(reader.readline(), timeout=600)
            if not raw_cmd:
                break
            line = _strip_telnet_iac(raw_cmd).decode("utf-8", errors="ignore").strip()
            output, should_close = session.execute(line)
            if output:
                writer.write(f"{output}\r\n".encode("utf-8"))
            if should_close:
                await writer.drain()
                break
            writer.write(f"{session.prompt}".encode("utf-8"))
            await writer.drain()
    except (asyncio.TimeoutError, ConnectionResetError, BrokenPipeError):
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def start_telnet_server(store: OLTStateStore) -> asyncio.AbstractServer:
    return await asyncio.start_server(
        lambda r, w: _handle_telnet_client(store, r, w),
        host="0.0.0.0",
        port=store.config.telnet_port,
    )


class _OLTSSHServer(asyncssh.SSHServer):
    def __init__(self, store: OLTStateStore) -> None:
        self.store = store

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return username == self.store.config.username and password == self.store.config.password


async def _handle_ssh_process(store: OLTStateStore, process: asyncssh.SSHServerProcess[str]) -> None:
    session = CLISession(store=store)
    if process.command:
        # Support non-interactive single command execution: ssh zte@ip -p 2225 "show card"
        session.mode = "priv"
        out, _ = session.execute(process.command)
        process.stdout.write(f"{out}\n")
        process.exit(0)
        return

    process.stdout.write(
        f"\r\nWelcome to ZXA10 C300 ({store.config.firmware_version}) Virtual OLT [SSH]\r\n{session.prompt}"
    )
    async for raw_line in process.stdin:
        line = raw_line.strip()
        output, should_close = session.execute(line)
        if output:
            process.stdout.write(f"{output}\r\n")
        if should_close:
            break
        process.stdout.write(session.prompt)
    process.exit(0)


async def start_ssh_server(store: OLTStateStore, host_key_path: Path) -> asyncssh.SSHAcceptor:
    if not host_key_path.exists():
        key = asyncssh.generate_private_key("ssh-ed25519")
        host_key_path.write_bytes(key.export_private_key())
    return await asyncssh.create_server(
        lambda: _OLTSSHServer(store),
        host="0.0.0.0",
        port=store.config.ssh_port,
        server_host_keys=[str(host_key_path)],
        process_factory=lambda proc: _handle_ssh_process(store, proc),
    )
