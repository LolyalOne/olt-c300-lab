"""Entrypoint unificado: sobe OLT C300 V1.2.5P3 + OLT C300 V2.1.0 + Painel Web (:8088)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import uvicorn

from core import OLTConfig, OLTStateStore
from servers import start_ssh_server, start_telnet_server
from snmp_agent import start_snmp_server
from web_panel import create_web_app

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"


async def run_all() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    olt_v125 = OLTStateStore(
        OLTConfig(
            olt_id="v125",
            hostname="OLT-C300-V125",
            firmware_version="V1.2.5P3",
            telnet_port=2325,
            ssh_port=2225,
            snmp_port=1165,
            db_path=DATA_DIR / "c300_v125.db",
        )
    )
    olt_v210 = OLTStateStore(
        OLTConfig(
            olt_id="v210",
            hostname="OLT-C300-V210",
            firmware_version="V2.1.0",
            telnet_port=2321,
            ssh_port=2221,
            snmp_port=1161,
            db_path=DATA_DIR / "c300_v210.db",
        )
    )
    stores = {"v125": olt_v125, "v210": olt_v210}

    host_key = DATA_DIR / "olt_ssh_host_ed25519"
    for s in stores.values():
        await start_telnet_server(s)
        await start_ssh_server(s, host_key)
        await start_snmp_server(s)
        print(
            f"[UP] {s.config.hostname} ({s.config.firmware_version}) -> "
            f"Telnet :{s.config.telnet_port} | SSH :{s.config.ssh_port} | SNMP :{s.config.snmp_port}/udp",
            flush=True,
        )

    app = create_web_app(stores)
    config = uvicorn.Config(app, host="0.0.0.0", port=8088, log_level="warning")
    server = uvicorn.Server(config)
    print("[UP] Painel Web OLT C300 Lab -> http://0.0.0.0:8088", flush=True)
    await server.serve()


if __name__ == "__main__":
    asyncio.run(run_all())
