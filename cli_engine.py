"""Motor CLI fiel ao ZTE ZXA10 C300 (ZXR10 ROS) — suporta V1.2.5P3 e V2.1.0."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from core import OLTStateStore


@dataclass
class CLISession:
    store: OLTStateStore
    mode: str = "user"  # user | priv | config | gpon_olt | gpon_onu | pon_onu_mng
    ctx_slot: int = 2
    ctx_port: int = 1
    ctx_onu_id: int = 1

    @property
    def prompt(self) -> str:
        host = self.store.config.hostname
        if self.mode == "user":
            return f"{host}>"
        if self.mode == "priv":
            return f"{host}#"
        if self.mode == "config":
            return f"{host}(config)#"
        if self.mode in ("gpon_olt", "gpon_onu"):
            return f"{host}(config-if)#"
        if self.mode == "pon_onu_mng":
            return f"{host}(gpon-onu-mng)#"
        return f"{host}#"

    def execute(self, raw_line: str) -> tuple[str, bool]:
        """Execute a single CLI line. Returns (output_text, should_close)."""
        line = raw_line.strip()
        if not line:
            return "", False

        if line == "?":
            return self._help_text(), False

        parts = line.split()
        cmd = parts[0].lower()
        is_v2 = self.store.config.firmware_version.startswith("V2")

        # Global exit / end / quit
        if cmd in ("quit", "logout"):
            return "Connection closed by OLT.", True
        if cmd == "end":
            if self.mode != "user":
                self.mode = "priv"
            return "", False
        if cmd == "exit":
            if self.mode == "user":
                return "Connection closed by OLT.", True
            if self.mode == "priv":
                self.mode = "user"
            elif self.mode == "config":
                self.mode = "priv"
            else:
                self.mode = "config"
            return "", False

        # Enable privilege mode
        if self.mode == "user":
            if cmd in ("en", "enable"):
                self.mode = "priv"
                return "", False
            if cmd in ("sh", "show"):
                return self._handle_show(parts[1:], is_v2), False
            return f"%Error: Invalid command '{line}'. Type 'enable' or '?'.", False

        # Privileged mode
        if self.mode == "priv":
            if (cmd in ("con", "conf", "configure")) and (len(parts) == 1 or parts[1].lower().startswith("t")):
                self.mode = "config"
                return "Enter configuration commands, one per line. End with CTRL/Z.", False
            if cmd in ("wr", "write"):
                self.store.log_event("INFO", "Configuração salva na NVRAM (write).")
                return "Building configuration...\r\n..[OK]", False
            if cmd in ("sh", "show"):
                return self._handle_show(parts[1:], is_v2), False
            return f"%Error: Unknown command '{line}'. Type '?' for help.", False

        # Global config mode
        if self.mode == "config":
            if cmd in ("sh", "show"):
                return self._handle_show(parts[1:], is_v2), False
            if cmd in ("wr", "write"):
                return "Building configuration...\r\n..[OK]", False
            if cmd in ("int", "interface") and len(parts) >= 2:
                return self._enter_interface(parts[1]), False
            if cmd == "pon-onu-mng" and len(parts) >= 2:
                return self._enter_pon_onu_mng(parts[1]), False
            if cmd == "hostname" and len(parts) >= 2:
                self.store.config.hostname = parts[1]
                return "", False
            return f"%Error: Unknown config command '{line}'.", False

        # interface gpon-olt_1/X/Y
        if self.mode == "gpon_olt":
            if cmd in ("sh", "show"):
                return self._handle_show(parts[1:], is_v2), False
            if cmd == "onu" and len(parts) >= 6:
                # onu <id> type <TYPE> sn <SN>
                m = re.match(r"onu\s+(\d+)\s+type\s+(\S+)\s+sn\s+(\S+)", line, re.IGNORECASE)
                if not m:
                    return "%Error: Syntax: onu <1-128> type <onu-type> sn <serial>", False
                onu_id = int(m.group(1))
                onu_type = m.group(2)
                sn = m.group(3)
                _, msg = self.store.authorize_onu(self.ctx_slot, self.ctx_port, onu_id, onu_type, sn)
                return msg, False
            if cmd == "no" and len(parts) >= 3 and parts[1].lower() == "onu":
                onu_id = int(parts[2])
                _, msg = self.store.remove_onu(self.ctx_slot, self.ctx_port, onu_id)
                return msg, False
            return f"%Error: Unknown gpon-olt command '{line}'.", False

        # interface gpon-onu_1/X/Y:Z
        if self.mode == "gpon_onu":
            if cmd in ("sh", "show"):
                return self._handle_show(parts[1:], is_v2), False
            onu = self.store.get_onu(self.ctx_slot, self.ctx_port, self.ctx_onu_id)
            if not onu:
                return "%Error: Active ONU no longer exists.", False
            if cmd == "name" and len(parts) >= 2:
                self.store.update_onu_field(self.ctx_slot, self.ctx_port, self.ctx_onu_id, "name", " ".join(parts[1:]))
                return "", False
            if cmd in ("desc", "description") and len(parts) >= 2:
                self.store.update_onu_field(self.ctx_slot, self.ctx_port, self.ctx_onu_id, "description", " ".join(parts[1:]))
                return "", False
            if cmd == "tcont" and len(parts) >= 4:
                tconts = json.loads(onu["tconts_json"] or "[]")
                tid = int(parts[1])
                tconts = [t for t in tconts if t["id"] != tid]
                tconts.append({"id": tid, "raw": line})
                self.store.update_onu_field(self.ctx_slot, self.ctx_port, self.ctx_onu_id, "tconts_json", json.dumps(tconts))
                return "", False
            if cmd == "gemport" and len(parts) >= 4:
                gems = json.loads(onu["gemports_json"] or "[]")
                gid = int(parts[1])
                gems = [g for g in gems if g["id"] != gid]
                gems.append({"id": gid, "raw": line})
                self.store.update_onu_field(self.ctx_slot, self.ctx_port, self.ctx_onu_id, "gemports_json", json.dumps(gems))
                return "", False
            if cmd == "service-port" and len(parts) >= 4:
                sports = json.loads(onu["service_ports_json"] or "[]")
                sid = int(parts[1])
                sports = [s for s in sports if s["id"] != sid]
                sports.append({"id": sid, "raw": line})
                self.store.update_onu_field(self.ctx_slot, self.ctx_port, self.ctx_onu_id, "service_ports_json", json.dumps(sports))
                return "", False
            if cmd == "switchport":
                return "", False
            return f"%Error: Unknown gpon-onu command '{line}'.", False

        # pon-onu-mng gpon-onu_1/X/Y:Z
        if self.mode == "pon_onu_mng":
            onu = self.store.get_onu(self.ctx_slot, self.ctx_port, self.ctx_onu_id)
            if not onu:
                return "%Error: Active ONU no longer exists.", False
            if cmd == "service":
                mng = json.loads(onu["mng_services_json"] or "[]")
                mng.append({"raw": line})
                self.store.update_onu_field(self.ctx_slot, self.ctx_port, self.ctx_onu_id, "mng_services_json", json.dumps(mng))
                return "", False
            if cmd == "reboot":
                self.store.log_event("INFO", f"Reboot remoto enviado para gpon-onu_1/{self.ctx_slot}/{self.ctx_port}:{self.ctx_onu_id}")
                return "Confirm to reboot? [yes/no]: yes\r\nONU reboot command sent successfully.", False
            if cmd in ("vlan", "wan-ip", "interface", "security-mgmt"):
                return "", False
            return f"%Error: Unknown pon-onu-mng command '{line}'.", False

        return "", False

    def _enter_interface(self, target: str) -> str:
        m_olt = re.match(r"gpon[-_]olt_1/(\d+)/(\d+)$", target, re.IGNORECASE)
        if m_olt:
            self.ctx_slot, self.ctx_port = int(m_olt.group(1)), int(m_olt.group(2))
            self.mode = "gpon_olt"
            return ""
        m_onu = re.match(r"gpon[-_]onu_1/(\d+)/(\d+):(\d+)$", target, re.IGNORECASE)
        if m_onu:
            slot, port, oid = int(m_onu.group(1)), int(m_onu.group(2)), int(m_onu.group(3))
            if not self.store.get_onu(slot, port, oid):
                return f"%Error: ONU gpon-onu_1/{slot}/{port}:{oid} not configured."
            self.ctx_slot, self.ctx_port, self.ctx_onu_id = slot, port, oid
            self.mode = "gpon_onu"
            return ""
        return f"%Error: Invalid interface '{target}'. Use gpon-olt_1/2/1 or gpon-onu_1/2/1:1."

    def _enter_pon_onu_mng(self, target: str) -> str:
        m_onu = re.match(r"gpon[-_]onu_1/(\d+)/(\d+):(\d+)$", target, re.IGNORECASE)
        if not m_onu:
            return "%Error: Syntax: pon-onu-mng gpon-onu_1/2/1:1"
        slot, port, oid = int(m_onu.group(1)), int(m_onu.group(2)), int(m_onu.group(3))
        if not self.store.get_onu(slot, port, oid):
            return f"%Error: ONU gpon-onu_1/{slot}/{port}:{oid} not configured."
        self.ctx_slot, self.ctx_port, self.ctx_onu_id = slot, port, oid
        self.mode = "pon_onu_mng"
        return ""

    def _handle_show(self, args: list[str], is_v2: bool) -> str:
        joined = " ".join(args).lower()
        if not args:
            return "%Error: Incomplete 'show' command."

        if joined.startswith("ver"):
            ver = self.store.config.firmware_version
            return (
                f"ZXA10 C300 Software, Version {ver} (Virtual Digital Twin)\r\n"
                f"Copyright (c) ZTE Corporation (Lab Emulation)\r\n"
                f"Control Board: SCXN | Hostname: {self.store.config.hostname}\r\n"
                f"Uptime: {self.store.uptime_ticks() // 100} seconds"
            )

        if joined.startswith("card"):
            lines = [
                "Rack Shelf Slot CfgType RealType Port  HardVer SoftVer    Status",
                "--------------------------------------------------------------------",
            ]
            for c in self.store.get_cards():
                lines.append(
                    f"{c['rack']:<4} {c['shelf']:<5} {c['slot']:<4} {c['cfg_type']:<7} {c['real_type']:<8} "
                    f"{c['ports']:<5} {c['hard_ver']:<7} {c['soft_ver']:<10} {c['status']}"
                )
            return "\r\n".join(lines)

        if "uncfg" in joined:
            uncfgs = self.store.get_uncfg_onus()
            if not uncfgs:
                return "%Code 32308-GPONSRV : No related information to show."
            if is_v2:
                lines = [
                    "OltIndex            Model                SN               PW",
                    "-------------------------------------------------------------------------",
                ]
                for idx, u in enumerate(uncfgs, 1):
                    lines.append(f"gpon-olt_1/{u['slot']}/{u['port']:<8} {u['onu_type']:<20} {u['sn']:<16} N/A")
                return "\r\n".join(lines)
            lines = [
                "OnuIndex                 Sn                  State",
                "---------------------------------------------------------------------",
            ]
            for idx, u in enumerate(uncfgs, 1):
                lines.append(f"gpon-onu_1/{u['slot']}/{u['port']}:{idx:<11} {u['sn']:<19} unknown")
            return "\r\n".join(lines)

        if "onu state" in joined:
            m = re.search(r"gpon[-_]olt_1/(\d+)/(\d+)", joined)
            if m:
                onus = self.store.get_onus(int(m.group(1)), int(m.group(2)))
            else:
                onus = self.store.get_onus()
            lines = [
                "OnuIndex               Admin State  OMCC State   Phase State  Channel",
                "-----------------------------------------------------------------------",
            ]
            for o in onus:
                idx_s = f"gpon-onu_1/{o['slot']}/{o['port']}:{o['onu_id']}"
                lines.append(
                    f"{idx_s:<22} {o['admin_state']:<12} {o['omcc_state']:<12} {o['phase_state']:<12} 1(GPON)"
                )
            lines.append(f"ONU Number: {sum(1 for o in onus if o['phase_state'] == 'working')}/{len(onus)}")
            return "\r\n".join(lines)

        if "detail-info" in joined:
            m = re.search(r"gpon[-_]onu_1/(\d+)/(\d+):(\d+)", joined)
            if not m:
                return "%Error: Syntax: show gpon onu detail-info gpon-onu_1/2/1:1"
            o = self.store.get_onu(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if not o:
                return "%Error: ONU not found."
            return "\r\n".join(
                [
                    f"ONU interface:         gpon-onu_1/{o['slot']}/{o['port']}:{o['onu_id']}",
                    f"  Name:                {o['name'] or 'N/A'}",
                    f"  Type:                {o['onu_type']}",
                    f"  State:               ready",
                    f"  Admin state:         {o['admin_state']}",
                    f"  Phase state:         {o['phase_state']}",
                    f"  Serial number:       {o['sn']}",
                    f"  Description:         {o['description'] or 'N/A'}",
                    f"  ONU Distance:        {o['distance_m']}m",
                    f"  Last Offline Reason: {o['last_offline_reason']}",
                ]
            )

        if "power attenuation" in joined:
            m = re.search(r"gpon[-_]onu_1/(\d+)/(\d+):(\d+)", joined)
            if not m:
                return "%Error: Syntax: show pon power attenuation gpon-onu_1/2/1:1"
            o = self.store.get_onu(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if not o:
                return "%Error: ONU not found."
            if o["phase_state"] != "working":
                return (
                    f"           OLT                  ONU              Attenuation\r\n"
                    f"--------------------------------------------------------------------------\r\n"
                    f" up      Rx :N/A                Tx:N/A           N/A\r\n"
                    f" down    Tx :3.200(dbm)         Rx:N/A           N/A  (State={o['phase_state']})"
                )
            down_att = round(3.2 - o["rx_power"], 3)
            up_att = round(o["tx_power"] - o["olt_rx_power"], 3)
            return (
                f"           OLT                  ONU              Attenuation\r\n"
                f"--------------------------------------------------------------------------\r\n"
                f" up      Rx :{o['olt_rx_power']:.3f}(dbm)      Tx:{o['tx_power']:.3f}(dbm)    {up_att:.3f}(dB)\r\n"
                f" down    Tx :3.200(dbm)         Rx:{o['rx_power']:.3f}(dbm)   {down_att:.3f}(dB)"
            )

        if "power onu-rx" in joined:
            m = re.search(r"gpon[-_]olt_1/(\d+)/(\d+)", joined)
            onus = self.store.get_onus(int(m.group(1)), int(m.group(2))) if m else self.store.get_onus()
            lines = ["Onu                  Rx power", "------------------------------------"]
            for o in onus:
                idx_s = f"gpon-onu_1/{o['slot']}/{o['port']}:{o['onu_id']}"
                val = f"{o['rx_power']:.3f}(dbm)" if o["phase_state"] == "working" else "N/A"
                lines.append(f"{idx_s:<20} {val}")
            return "\r\n".join(lines)

        if joined.startswith("run"):
            lines = [f"!\r\nhostname {self.store.config.hostname}", f"! Firmware: {self.store.config.firmware_version}", "!"]
            onus = self.store.get_onus()
            by_olt: dict[tuple[int, int], list[dict[str, Any]]] = {}
            for o in onus:
                by_olt.setdefault((o["slot"], o["port"]), []).append(o)
            for (slot, port), items in sorted(by_olt.items()):
                lines.append(f"interface gpon-olt_1/{slot}/{port}")
                for o in items:
                    lines.append(f"  onu {o['onu_id']} type {o['onu_type']} sn {o['sn']}")
                lines.append("!")
            for o in onus:
                lines.append(f"interface gpon-onu_1/{o['slot']}/{o['port']}:{o['onu_id']}")
                if o["name"]:
                    lines.append(f"  name {o['name']}")
                if o["description"]:
                    lines.append(f"  description {o['description']}")
                for t in json.loads(o["tconts_json"] or "[]"):
                    raw_t = t.get("raw") or f"tcont {t['id']} name {t['name']} profile {t['profile']}"
                    lines.append(f"  {raw_t}")
                for g in json.loads(o["gemports_json"] or "[]"):
                    raw_g = g.get("raw") or f"gemport {g['id']} name {g['name']} tcont {g['tcont']}"
                    lines.append(f"  {raw_g}")
                for sp in json.loads(o["service_ports_json"] or "[]"):
                    raw_sp = sp.get("raw") or f"service-port {sp['id']} vport {sp['vport']} user-vlan {sp['user_vlan']} vlan {sp['vlan']}"
                    lines.append(f"  {raw_sp}")
                lines.append("!")
            return "\r\n".join(lines)

        return f"%Error: Unsupported show command 'show {' '.join(args)}'."

    def _help_text(self) -> str:
        return "\r\n".join(
            [
                "Comandos disponíveis (ZTE C300 Virtual):",
                "  enable | configure terminal | exit | end | write | quit",
                "  show version | show card | show running-config",
                "  show gpon onu uncfg   (ou show pon onu uncfg na V2.1.0)",
                "  show gpon onu state [gpon-olt_1/2/1]",
                "  show gpon onu detail-info gpon-onu_1/2/1:1",
                "  show pon power attenuation gpon-onu_1/2/1:1",
                "  show pon power onu-rx [gpon-olt_1/2/1]",
                "  interface gpon-olt_1/2/1  -> onu <id> type <MODEL> sn <SN> | no onu <id>",
                "  interface gpon-onu_1/2/1:1 -> name | description | tcont | gemport | service-port",
                "  pon-onu-mng gpon-onu_1/2/1:1 -> service | reboot",
            ]
        )
