"""Núcleo de estado persistente da OLT Virtual ZTE ZXA10 C300 (V1.2.5P3 e V2.1.0)."""

from __future__ import annotations

import json
import random
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

# ZTE C300 SNMP phase state codes (1.3.6.1.4.1.3902.1012.3.28.2.1.4)
ONU_STATE_CODES: dict[str, int] = {
    "logging": 0,
    "los": 1,
    "syncMib": 2,
    "working": 3,
    "dyinggasp": 4,
    "authFailed": 5,
    "offline": 6,
}

DEFAULT_CARDS: list[dict[str, Any]] = [
    {"rack": 1, "shelf": 1, "slot": 2, "cfg_type": "GTGH", "real_type": "GTGHG", "ports": 16, "hard_ver": "V1.0", "soft_ver": "V1.2.5P3", "status": "INSERVICE"},
    {"rack": 1, "shelf": 1, "slot": 3, "cfg_type": "GTGO", "real_type": "GTGOG", "ports": 8, "hard_ver": "V1.0", "soft_ver": "V1.2.5P3", "status": "INSERVICE"},
    {"rack": 1, "shelf": 1, "slot": 10, "cfg_type": "SCXN", "real_type": "SCXN", "ports": 4, "hard_ver": "V1.0", "soft_ver": "V1.2.5P3", "status": "INSERVICE"},
    {"rack": 1, "shelf": 1, "slot": 11, "cfg_type": "SCXN", "real_type": "SCXN", "ports": 4, "hard_ver": "V1.0", "soft_ver": "V1.2.5P3", "status": "STANDBY"},
    {"rack": 1, "shelf": 1, "slot": 19, "cfg_type": "PRWH", "real_type": "PRWH", "ports": 0, "hard_ver": "V1.0", "soft_ver": "", "status": "INSERVICE"},
    {"rack": 1, "shelf": 1, "slot": 20, "cfg_type": "PRWH", "real_type": "PRWH", "ports": 0, "hard_ver": "V1.0", "soft_ver": "", "status": "INSERVICE"},
    {"rack": 1, "shelf": 1, "slot": 21, "cfg_type": "HUTQ", "real_type": "HUTQ", "ports": 4, "hard_ver": "V1.0", "soft_ver": "V1.2.5P3", "status": "INSERVICE"},
]


def encode_pon_ifindex(shelf: int, slot: int, port: int) -> int:
    """Standard ZTE C300 GPON OLT ifIndex encoding (268500992 + slot/port offset)."""
    # ZTE C300 GPON-OLT ifIndex: 0x10000000 | (shelf << 16) | (slot << 8) | port
    return (0x10 << 24) | (shelf << 16) | (slot << 8) | port


@dataclass
class OLTConfig:
    olt_id: str
    hostname: str
    firmware_version: str  # "V1.2.5P3" or "V2.1.0"
    telnet_port: int
    ssh_port: int
    snmp_port: int
    db_path: Path
    username: str = "zte"
    password: str = "zte"
    enable_password: str = "zxr10"
    snmp_community: str = "public"
    started_at: float = field(default_factory=time.time)


class OLTStateStore:
    """SQLite-backed state for a virtual ZTE ZXA10 C300 OLT."""

    def __init__(self, config: OLTConfig) -> None:
        self.config = config
        self.config.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.config.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_if_empty()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS cards (
                rack INTEGER,
                shelf INTEGER,
                slot INTEGER PRIMARY KEY,
                cfg_type TEXT,
                real_type TEXT,
                ports INTEGER,
                hard_ver TEXT,
                soft_ver TEXT,
                status TEXT
            );
            CREATE TABLE IF NOT EXISTS onus (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shelf INTEGER DEFAULT 1,
                slot INTEGER NOT NULL,
                port INTEGER NOT NULL,
                onu_id INTEGER NOT NULL,
                onu_type TEXT NOT NULL,
                sn TEXT NOT NULL UNIQUE,
                name TEXT DEFAULT '',
                description TEXT DEFAULT '',
                admin_state TEXT DEFAULT 'enable',
                omcc_state TEXT DEFAULT 'enable',
                phase_state TEXT DEFAULT 'working',
                rx_power REAL DEFAULT -18.5,
                tx_power REAL DEFAULT 2.1,
                olt_rx_power REAL DEFAULT -19.2,
                distance_m INTEGER DEFAULT 1420,
                tconts_json TEXT DEFAULT '[]',
                gemports_json TEXT DEFAULT '[]',
                service_ports_json TEXT DEFAULT '[]',
                mng_services_json TEXT DEFAULT '[]',
                last_offline_reason TEXT DEFAULT 'N/A',
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(shelf, slot, port, onu_id)
            );
            CREATE TABLE IF NOT EXISTS uncfg_onus (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shelf INTEGER DEFAULT 1,
                slot INTEGER NOT NULL,
                port INTEGER NOT NULL,
                sn TEXT NOT NULL UNIQUE,
                onu_type TEXT DEFAULT 'ZTE-F660',
                discovered_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS event_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT DEFAULT CURRENT_TIMESTAMP,
                severity TEXT,
                message TEXT
            );
            """
        )
        self.conn.commit()

    def _seed_if_empty(self) -> None:
        cur = self.conn.cursor()
        card_count = cur.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
        if card_count == 0:
            for c in DEFAULT_CARDS:
                soft_ver = self.config.firmware_version if c["soft_ver"] else ""
                cur.execute(
                    "INSERT INTO cards (rack, shelf, slot, cfg_type, real_type, ports, hard_ver, soft_ver, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (c["rack"], c["shelf"], c["slot"], c["cfg_type"], c["real_type"], c["ports"], c["hard_ver"], soft_ver, c["status"]),
                )

        onu_count = cur.execute("SELECT COUNT(*) FROM onus").fetchone()[0]
        uncfg_count = cur.execute("SELECT COUNT(*) FROM uncfg_onus").fetchone()[0]
        if onu_count == 0 and uncfg_count == 0:
            rng = random.Random(125 if self.config.firmware_version.startswith("V1") else 210)
            mac_prefix_byte = 0x12 if self.config.firmware_version.startswith("V1") else 0x21
            models = ("EG8010H", "HG8010H", "EG8010Hv6")
            bairros = ("Centro", "Jardim Brasil", "Urbis I", "Urbis II", "Urbis III", "Maria Preta", "Andaiá", "Cajueiro")

            # Exact 70-10-10-10 ratio across 100 ONUs
            profiles = (
                [("good", "working")] * 70
                + [("degraded", "working")] * 10
                + [("los", "los")] * 10
                + [("dyinggasp", "dyinggasp")] * 10
            )
            rng.shuffle(profiles)

            for idx, (kind, phase) in enumerate(profiles, start=1):
                # Distribute 25 ONUs per PON port across slot 2, ports 1..4 (GTGH 16-port GPON)
                slot = 2
                port = ((idx - 1) // 25) + 1
                onu_id = ((idx - 1) % 25) + 1
                otype = models[idx % len(models)]

                # Real GPON Huawei serial: HWTC + 8 hex chars derived from MAC (48:57:<prefix>:<b3>:<b4>:<b5>)
                b3 = (idx * 7) % 256
                b4 = (idx * 13 + port * 19) % 256
                b5 = (idx * 29 + onu_id * 3) % 256
                mac_str = f"48:57:{mac_prefix_byte:02X}:{b3:02X}:{b4:02X}:{b5:02X}"
                sn = f"HWTC{mac_prefix_byte:02X}{b3:02X}{b4:02X}{b5:02X}"

                if kind == "good":
                    rx = round(rng.uniform(-23.2, -16.6), 2)
                    tx = round(rng.uniform(1.8, 2.6), 2)
                    orx = round(rx - rng.uniform(0.4, 1.1), 2)
                    dist = rng.randint(350, 3600)
                    reason = "N/A"
                    name = f"CLI_{idx:03d}_OK"
                elif kind == "degraded":
                    rx = round(rng.uniform(-30.4, -27.2), 2)
                    tx = round(rng.uniform(1.3, 1.8), 2)
                    orx = round(rx - rng.uniform(0.5, 1.2), 2)
                    dist = rng.randint(3800, 6900)
                    reason = "LowRxPower"
                    name = f"CLI_{idx:03d}_SINAL_ALTO"
                elif kind == "los":
                    rx, tx, orx, dist = -40.0, 0.0, -40.0, 0
                    reason = "LOSi"
                    name = f"CLI_{idx:03d}_LOS"
                else:
                    rx, tx, orx = -40.0, 0.0, -40.0
                    dist = rng.randint(400, 4200)
                    reason = "DyingGasp"
                    name = f"CLI_{idx:03d}_ENERGIA"

                desc = f"{bairros[idx % len(bairros)]} | MAC {mac_str}"
                vlan = 100 + port
                tconts = json.dumps([{"id": 1, "name": "TCONT_NET", "profile": "UP-500M"}])
                gems = json.dumps([{"id": 1, "name": "GEM_NET", "tcont": 1}])
                sports = json.dumps([{"id": 1, "vport": 1, "user_vlan": vlan, "vlan": vlan}])
                mng = json.dumps([{"name": "INTERNET", "gemport": 1, "vlan": vlan}])

                cur.execute(
                    """INSERT INTO onus (shelf, slot, port, onu_id, onu_type, sn, name, description,
                       phase_state, rx_power, tx_power, olt_rx_power, distance_m,
                       tconts_json, gemports_json, service_ports_json, mng_services_json, last_offline_reason)
                       VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (slot, port, onu_id, otype, sn, name, desc, phase, rx, tx, orx, dist, tconts, gems, sports, mng, reason),
                )

            # 3 unconfigured Huawei EchoLife 8010 ONUs ready for authorization
            seed_uncfg = [
                (1, 2, 1, f"HWTC{mac_prefix_byte:02X}FE0001", "EG8010H"),
                (1, 2, 2, f"HWTC{mac_prefix_byte:02X}FE0002", "HG8010H"),
                (1, 2, 3, f"HWTC{mac_prefix_byte:02X}FE0003", "EG8010Hv6"),
            ]
            for shelf, slot, port, sn, otype in seed_uncfg:
                cur.execute(
                    "INSERT INTO uncfg_onus (shelf, slot, port, sn, onu_type) VALUES (?, ?, ?, ?, ?)",
                    (shelf, slot, port, sn, otype),
                )
            self.log_event(
                "INFO",
                f"OLT {self.config.hostname} ({self.config.firmware_version}) inicializada: 100 ONUs Huawei EchoLife 8010 (70 boas, 10 degradadas, 10 LOS, 10 DyingGasp).",
            )
        self.conn.commit()

    def reset_lab(self) -> None:
        cur = self.conn.cursor()
        cur.executescript("DELETE FROM onus; DELETE FROM uncfg_onus; DELETE FROM event_logs;")
        self.conn.commit()
        self._seed_if_empty()

    def log_event(self, severity: str, message: str) -> None:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.conn.execute("INSERT INTO event_logs (ts, severity, message) VALUES (?, ?, ?)", (ts, severity, message))
        self.conn.commit()

    def get_cards(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM cards ORDER BY slot").fetchall()]

    def get_onus(self, slot: int | None = None, port: int | None = None) -> list[dict[str, Any]]:
        if slot is not None and port is not None:
            rows = self.conn.execute(
                "SELECT * FROM onus WHERE slot=? AND port=? ORDER BY onu_id", (slot, port)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM onus ORDER BY slot, port, onu_id").fetchall()
        return [dict(r) for r in rows]

    def get_onu(self, slot: int, port: int, onu_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM onus WHERE slot=? AND port=? AND onu_id=?", (slot, port, onu_id)
        ).fetchone()
        return dict(row) if row else None

    def get_uncfg_onus(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM uncfg_onus ORDER BY slot, port, id").fetchall()]

    def get_logs(self, limit: int = 30) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM event_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]

    def plug_uncfg_onu(self, slot: int = 2, port: int = 1, sn: str | None = None, onu_type: str = "EG8010H") -> dict[str, Any]:
        if not sn:
            b = [random.randint(0, 255) for _ in range(4)]
            sn = f"HWTC{b[0]:02X}{b[1]:02X}{b[2]:02X}{b[3]:02X}"
        sn = sn.upper().strip()
        self.conn.execute(
            "INSERT OR REPLACE INTO uncfg_onus (shelf, slot, port, sn, onu_type) VALUES (1, ?, ?, ?, ?)",
            (slot, port, sn, onu_type),
        )
        self.log_event("NOTICE", f"Nova ONU detectada em gpon-olt_1/{slot}/{port}: SN={sn} ({onu_type})")
        self.conn.commit()
        return {"slot": slot, "port": port, "sn": sn, "onu_type": onu_type}

    def authorize_onu(self, slot: int, port: int, onu_id: int, onu_type: str, sn: str) -> tuple[bool, str]:
        sn = sn.upper().strip()
        existing = self.get_onu(slot, port, onu_id)
        if existing:
            return False, f"%Error: ONU gpon-onu_1/{slot}/{port}:{onu_id} already exists."
        dup_sn = self.conn.execute("SELECT slot, port, onu_id FROM onus WHERE sn=?", (sn,)).fetchone()
        if dup_sn:
            return False, f"%Error: Serial {sn} already registered at gpon-onu_1/{dup_sn['slot']}/{dup_sn['port']}:{dup_sn['onu_id']}."

        rx = round(random.uniform(-21.5, -16.8), 2)
        tx = round(random.uniform(1.8, 2.5), 2)
        orx = round(rx - random.uniform(0.4, 1.2), 2)
        dist = random.randint(450, 3800)

        self.conn.execute(
            """INSERT INTO onus (shelf, slot, port, onu_id, onu_type, sn, name, description,
               phase_state, rx_power, tx_power, olt_rx_power, distance_m)
               VALUES (1, ?, ?, ?, ?, ?, ?, '', 'working', ?, ?, ?, ?)""",
            (slot, port, onu_id, onu_type, sn, f"ONU-{onu_id}", rx, tx, orx, dist),
        )
        self.conn.execute("DELETE FROM uncfg_onus WHERE sn=?", (sn,))
        self.log_event("INFO", f"ONU autorizada: gpon-onu_1/{slot}/{port}:{onu_id} type={onu_type} sn={sn}")
        self.conn.commit()
        return True, "[Successful]"

    def remove_onu(self, slot: int, port: int, onu_id: int) -> tuple[bool, str]:
        onu = self.get_onu(slot, port, onu_id)
        if not onu:
            return False, f"%Error: ONU gpon-onu_1/{slot}/{port}:{onu_id} does not exist."
        self.conn.execute("DELETE FROM onus WHERE slot=? AND port=? AND onu_id=?", (slot, port, onu_id))
        self.conn.execute(
            "INSERT OR IGNORE INTO uncfg_onus (shelf, slot, port, sn, onu_type) VALUES (1, ?, ?, ?, ?)",
            (slot, port, onu["sn"], onu["onu_type"]),
        )
        self.log_event("WARNING", f"ONU removida: gpon-onu_1/{slot}/{port}:{onu_id} (SN={onu['sn']} voltou para uncfg)")
        self.conn.commit()
        return True, "[Successful]"

    def update_onu_field(self, slot: int, port: int, onu_id: int, field_name: str, value: Any) -> bool:
        allowed = {
            "name", "description", "phase_state", "rx_power", "tx_power",
            "olt_rx_power", "last_offline_reason", "tconts_json",
            "gemports_json", "service_ports_json", "mng_services_json",
        }
        if field_name not in allowed:
            return False
        cur = self.conn.execute(
            f"UPDATE onus SET {field_name}=?, updated_at=CURRENT_TIMESTAMP WHERE slot=? AND port=? AND onu_id=?",
            (value, slot, port, onu_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def inject_fault(self, slot: int, port: int, onu_id: int, scenario: str) -> tuple[bool, str]:
        onu = self.get_onu(slot, port, onu_id)
        if not onu:
            return False, "ONU não encontrada."
        sc = scenario.lower()
        if sc == "los":
            self.conn.execute(
                "UPDATE onus SET phase_state='los', rx_power=-40.0, tx_power=0.0, olt_rx_power=-40.0, last_offline_reason='LOSi' WHERE slot=? AND port=? AND onu_id=?",
                (slot, port, onu_id),
            )
            self.log_event("CRITICAL", f"ALARM LOS em gpon-onu_1/{slot}/{port}:{onu_id} ({onu['sn']}) - Fibra rompida/desconectada")
        elif sc == "dyinggasp":
            self.conn.execute(
                "UPDATE onus SET phase_state='dyinggasp', rx_power=-40.0, tx_power=0.0, olt_rx_power=-40.0, last_offline_reason='DyingGasp' WHERE slot=? AND port=? AND onu_id=?",
                (slot, port, onu_id),
            )
            self.log_event("WARNING", f"ALARM DyingGasp em gpon-onu_1/{slot}/{port}:{onu_id} ({onu['sn']}) - Falta de energia")
        elif sc == "degraded":
            self.conn.execute(
                "UPDATE onus SET phase_state='working', rx_power=-29.6, tx_power=1.5, olt_rx_power=-30.4, last_offline_reason='LowRxPower' WHERE slot=? AND port=? AND onu_id=?",
                (slot, port, onu_id),
            )
            self.log_event("WARNING", f"Sinal degradado (-29.6 dBm) em gpon-onu_1/{slot}/{port}:{onu_id} ({onu['sn']})")
        elif sc == "working":
            self.conn.execute(
                "UPDATE onus SET phase_state='working', rx_power=-18.4, tx_power=2.2, olt_rx_power=-19.0, last_offline_reason='N/A' WHERE slot=? AND port=? AND onu_id=?",
                (slot, port, onu_id),
            )
            self.log_event("INFO", f"ONU restaurada (working, -18.4 dBm): gpon-onu_1/{slot}/{port}:{onu_id} ({onu['sn']})")
        else:
            return False, f"Cenário desconhecido: {scenario}"
        self.conn.commit()
        return True, f"Cenário '{sc}' aplicado em gpon-onu_1/{slot}/{port}:{onu_id}."

    def uptime_ticks(self) -> int:
        return int((time.time() - self.config.started_at) * 100)
