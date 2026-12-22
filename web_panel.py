"""Painel Web (FastAPI) para controlar simultaneamente as OLTs C300 V1.2.5P3 e V2.1.0."""

from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from cli_engine import CLISession
from core import OLTStateStore

ALERTS_ENV_PATH = Path("/opt/olt-c300-lab/alerts.env")
RECEIVED_ALERTS: list[dict[str, Any]] = []


def _load_alerts_env() -> dict[str, str]:
    cfg: dict[str, str] = {}
    if ALERTS_ENV_PATH.exists():
        for line in ALERTS_ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("ALERT_TELEGRAM_BOT_TOKEN", "ALERT_TELEGRAM_CHAT_ID", "ALERT_WHATSAPP_WEBHOOK_URL"):
        if os.getenv(k):
            cfg[k] = os.environ[k]
    return cfg


def _dispatch_external_alert(payload: dict[str, Any]) -> list[str]:
    cfg = _load_alerts_env()
    delivered: list[str] = []
    text = payload.get("message") or f"[{payload.get('status')}] {payload.get('host')}: {payload.get('trigger')} (valor={payload.get('value')})"

    tg_token = cfg.get("ALERT_TELEGRAM_BOT_TOKEN", "")
    tg_chat = cfg.get("ALERT_TELEGRAM_CHAT_ID", "")
    if tg_token and tg_chat:
        try:
            url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
            data = json.dumps({"chat_id": tg_chat, "text": text}).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8):
                delivered.append("telegram")
        except Exception as exc:
            delivered.append(f"telegram_err:{exc}")

    wa_url = cfg.get("ALERT_WHATSAPP_WEBHOOK_URL", "")
    if wa_url:
        try:
            data = json.dumps({"text": text, **payload}).encode("utf-8")
            req = urllib.request.Request(wa_url, data=data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=8):
                delivered.append("whatsapp_webhook")
        except Exception as exc:
            delivered.append(f"whatsapp_err:{exc}")

    return delivered


class PlugONUReq(BaseModel):
    slot: int = 2
    port: int = 1
    onu_type: str = "EG8010H"
    sn: str | None = None


class FaultReq(BaseModel):
    slot: int
    port: int
    onu_id: int
    scenario: str  # los | dyinggasp | degraded | working


class MassFaultReq(BaseModel):
    slot: int = 2
    port: int = 1
    scenario: str = "los"  # los | dyinggasp | working
    count: int = 15


class CLIReq(BaseModel):
    commands: list[str]


class AlertWebhookReq(BaseModel):
    host: str = ""
    trigger: str = ""
    status: str = ""
    severity: str = ""
    value: str = ""
    event_time: str = ""
    message: str = ""


DASHBOARD_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>OLT ZTE C300 Virtual Lab (V1.2.5P3 &amp; V2.1.0)</title>
<style>
  * { box-sizing: border-box; font-family: 'Segoe UI', system-ui, sans-serif; }
  body { margin: 0; background: #070b14; color: #e2e8f0; padding: 20px; }
  h1 { margin: 0 0 6px; font-size: 24px; color: #38bdf8; }
  .sub { color: #94a3b8; margin-bottom: 18px; font-size: 14px; }
  .tabs { display: flex; gap: 10px; margin-bottom: 18px; flex-wrap: wrap; }
  .tab { padding: 10px 18px; border-radius: 10px; border: 1px solid #334155; background: #0f172a; color: #cbd5e1; cursor: pointer; font-weight: 700; }
  .tab.active { background: #0284c7; border-color: #38bdf8; color: #fff; }
  .grid { display: grid; grid-template-columns: 1.25fr 0.75fr; gap: 16px; }
  @media (max-width: 1024px) { .grid { grid-template-columns: 1fr; } }
  .card { background: #0f172a; border: 1px solid #1e293b; border-radius: 14px; padding: 16px; margin-bottom: 16px; }
  .card h2 { margin: 0 0 12px; font-size: 16px; color: #7dd3fc; display: flex; justify-content: space-between; align-items: center; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { text-align: left; padding: 8px; border-bottom: 1px solid #1e293b; }
  th { color: #94a3b8; font-weight: 600; }
  .badge { padding: 3px 8px; border-radius: 999px; font-size: 11px; font-weight: 700; text-transform: uppercase; }
  .st-working { background: #064e3b; color: #34d399; }
  .st-los { background: #7f1d1d; color: #fca5a5; }
  .st-dyinggasp { background: #78350f; color: #fcd34d; }
  .btn { padding: 5px 9px; border-radius: 7px; border: 1px solid #334155; background: #1e293b; color: #e2e8f0; cursor: pointer; font-size: 12px; margin-right: 4px; }
  .btn:hover { background: #334155; }
  .btn-red { border-color: #ef4444; color: #fca5a5; }
  .btn-amber { border-color: #f59e0b; color: #fcd34d; }
  .btn-green { border-color: #10b981; color: #6ee7b7; }
  .btn-blue { background: #0284c7; border-color: #38bdf8; color: #fff; font-weight: 700; }
  .cli-out { background: #020617; border: 1px solid #1e293b; border-radius: 10px; padding: 12px; font-family: Consolas, monospace; font-size: 12.5px; color: #a7f3d0; height: 290px; overflow: auto; white-space: pre-wrap; }
  .cli-row { display: flex; gap: 8px; margin-top: 10px; }
  input, select { background: #020617; border: 1px solid #334155; color: #f8fafc; padding: 8px 10px; border-radius: 8px; font-size: 13px; }
  .cli-row input { flex: 1; font-family: Consolas, monospace; }
  .info-bar { display: flex; gap: 14px; flex-wrap: wrap; font-size: 12.5px; color: #94a3b8; margin-bottom: 14px; }
  .info-bar code { color: #38bdf8; background: #020617; padding: 2px 6px; border-radius: 6px; }
  .logs { font-family: Consolas, monospace; font-size: 12px; max-height: 180px; overflow: auto; color: #cbd5e1; }
</style>
</head>
<body>
  <h1>OLT ZTE ZXA10 C300 — Digital Twin Lab</h1>
  <div class="sub">Duas OLTs virtuais simultâneas (<b>V1.2.5P3</b> e <b>V2.1.0</b>) com Telnet, SSH, SNMP v2c e injeção de falhas GPON em tempo real.</div>
  <div class="tabs" id="tabs"></div>
  <div class="info-bar" id="connInfo"></div>

  <div class="grid">
    <div>
      <div class="card">
        <h2>
          <span id="onuSummary">ONUs Autorizadas (100)</span>
          <div>
            <select id="filterState" onchange="renderOnus()">
              <option value="all">Todas</option>
              <option value="good">Sinal Bom</option>
              <option value="degraded">Degradado (&lt;-27dBm)</option>
              <option value="los">LOS</option>
              <option value="dyinggasp">DyingGasp</option>
            </select>
            <button class="btn btn-blue" onclick="plugONU()">+ Plugar Nova ONU (HWTC)</button>
            <button class="btn btn-red" onclick="massFault('los', 15)">⚡ Queda em Massa (-15 PON 1)</button>
            <button class="btn btn-green" onclick="massFault('working', 25)">♻️ Restaurar PON 1</button>
            <button class="btn" onclick="resetLab()">Resetar Lab</button>
          </div>
        </h2>
        <div style="max-height:460px; overflow:auto;">
        <table>
          <thead><tr><th>Interface</th><th>SN (HWTC) / Modelo</th><th>Nome / MAC</th><th>Estado</th><th>RX (dBm)</th><th>Simular Falha</th></tr></thead>
          <tbody id="onuBody"></tbody>
        </table>
        </div>
      </div>

      <div class="card">
        <h2>ONUs Aguardando Autorização (uncfg)</h2>
        <table>
          <thead><tr><th>PON</th><th>Serial (SN)</th><th>Modelo</th><th>Comando Rápido</th></tr></thead>
          <tbody id="uncfgBody"></tbody>
        </table>
      </div>
    </div>

    <div>
      <div class="card">
        <h2>Terminal CLI Rápido (ZTE C300)</h2>
        <div class="cli-out" id="cliOut">Clique em um botão rápido ou digite comandos (ex: show card, show gpon onu uncfg, show gpon onu state)...</div>
        <div style="margin-top:8px; display:flex; flex-wrap:wrap; gap:6px;">
          <button class="btn" onclick="runPreset(['show version'])">show version</button>
          <button class="btn" onclick="runPreset(['show card'])">show card</button>
          <button class="btn" onclick="runPreset(['show gpon onu uncfg'])">uncfg</button>
          <button class="btn" onclick="runPreset(['show gpon onu state gpon-olt_1/2/1'])">state 1/2/1</button>
          <button class="btn" onclick="runPreset(['show pon power onu-rx gpon-olt_1/2/1'])">power rx</button>
        </div>
        <div class="cli-row">
          <input id="cliInput" placeholder="Ex: show pon power attenuation gpon-onu_1/2/1:1" onkeydown="if(event.key==='Enter') sendCli()" />
          <button class="btn btn-blue" onclick="sendCli()">Enviar</button>
        </div>
      </div>

      <div class="card">
        <h2>Alertas Zabbix (Mudança Repentina / Envio de Mensagem)</h2>
        <div class="logs" id="alertsBox" style="color:#fca5a5;">Nenhum alerta disparado pelo Zabbix ainda.</div>
      </div>

      <div class="card">
        <h2>Eventos / Alarmes da OLT</h2>
        <div class="logs" id="logsBox"></div>
      </div>
    </div>
  </div>

<script>
let currentOlt = 'v125';
let cachedOnus = [];

function renderOnus() {
  const f = document.getElementById('filterState').value;
  const good = cachedOnus.filter(o => o.phase_state === 'working' && o.rx_power > -27.0).length;
  const deg = cachedOnus.filter(o => o.phase_state === 'working' && o.rx_power <= -27.0).length;
  const los = cachedOnus.filter(o => o.phase_state === 'los').length;
  const dg = cachedOnus.filter(o => o.phase_state === 'dyinggasp').length;
  document.getElementById('onuSummary').textContent =
    `ONUs (${cachedOnus.length}) — ${good} Bom | ${deg} Degradado | ${los} LOS | ${dg} DyingGasp`;

  const list = cachedOnus.filter(o => {
    if (f === 'good') return o.phase_state === 'working' && o.rx_power > -27.0;
    if (f === 'degraded') return o.phase_state === 'working' && o.rx_power <= -27.0;
    if (f === 'los') return o.phase_state === 'los';
    if (f === 'dyinggasp') return o.phase_state === 'dyinggasp';
    return true;
  });

  document.getElementById('onuBody').innerHTML = list.map(o => `
    <tr>
      <td><b>1/${o.slot}/${o.port}:${o.onu_id}</b></td>
      <td><code>${o.sn}</code><br/><small style="color:#94a3b8">${o.onu_type}</small></td>
      <td>${o.name || '-'}<br/><small style="color:#64748b">${o.description || ''}</small></td>
      <td><span class="badge st-${o.phase_state}">${o.phase_state}</span></td>
      <td style="color:${o.phase_state==='working' && o.rx_power<=-27 ? '#fbbf24' : '#e2e8f0'}">${o.phase_state === 'working' ? o.rx_power.toFixed(1) : 'N/A'}</td>
      <td>
        <button class="btn btn-red" onclick="fault(${o.slot},${o.port},${o.onu_id},'los')">LOS</button>
        <button class="btn btn-amber" onclick="fault(${o.slot},${o.port},${o.onu_id},'dyinggasp')">Energia</button>
        <button class="btn" onclick="fault(${o.slot},${o.port},${o.onu_id},'degraded')">-29.6</button>
        <button class="btn btn-green" onclick="fault(${o.slot},${o.port},${o.onu_id},'working')">OK</button>
      </td>
    </tr>
  `).join('');
}

async function loadState() {
  const res = await fetch('/api/olts');
  const data = await res.json();
  const tabs = document.getElementById('tabs');
  tabs.innerHTML = data.olts.map(o =>
    `<button class="tab ${o.olt_id === currentOlt ? 'active' : ''}" onclick="switchOlt('${o.olt_id}')">${o.hostname} (${o.firmware_version})</button>`
  ).join('');

  const cur = data.olts.find(o => o.olt_id === currentOlt) || data.olts[0];
  currentOlt = cur.olt_id;
  document.getElementById('connInfo').innerHTML = `
    <span>Telnet: <code>telnet ${location.hostname} ${cur.telnet_port}</code></span>
    <span>SSH: <code>ssh zte@${location.hostname} -p ${cur.ssh_port}</code> (senha: <code>zte</code>)</span>
    <span>SNMP v2c: <code>${location.hostname}:${cur.snmp_port}</code> (community: <code>public</code>)</span>
  `;

  const stRes = await fetch(`/api/olt/${currentOlt}/state`);
  const st = await stRes.json();
  cachedOnus = st.onus;
  renderOnus();

  document.getElementById('uncfgBody').innerHTML = st.uncfg.length ? st.uncfg.map(u => `
    <tr>
      <td>gpon-olt_1/${u.slot}/${u.port}</td>
      <td><code>${u.sn}</code></td>
      <td>${u.onu_type}</td>
      <td><button class="btn btn-blue" onclick="quickAuth(${u.slot},${u.port},'${u.onu_type}','${u.sn}')">Autorizar via CLI</button></td>
    </tr>
  `).join('') : '<tr><td colspan="4" style="color:#64748b">Nenhuma ONU pendente.</td></tr>';

  document.getElementById('logsBox').innerHTML = st.logs.map(l => `[${l.ts}] <b>${l.severity}</b>: ${l.message}`).join('<br/>');

  try {
    const aRes = await fetch('/api/alerts');
    const aData = await aRes.json();
    document.getElementById('alertsBox').innerHTML = aData.alerts.length
      ? aData.alerts.map(a => `[${a.received_at}] <b>${a.status}</b> (${a.host}): ${a.trigger} | valor=${a.value} | canais=${(a.delivered||[]).join(',') || 'painel-local'}`).join('<br/>')
      : 'Nenhum alerta disparado pelo Zabbix ainda. Clique em "Queda em Massa (-15 PON 1)" para testar!';
  } catch (e) {}
}

function switchOlt(id) { currentOlt = id; loadState(); }

async function plugONU() {
  await fetch(`/api/olt/${currentOlt}/plug`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({slot:2, port:1, onu_type:'EG8010H'}) });
  loadState();
}

async function fault(slot, port, onu_id, scenario) {
  await fetch(`/api/olt/${currentOlt}/fault`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({slot, port, onu_id, scenario}) });
  loadState();
}

async function massFault(scenario, count) {
  await fetch(`/api/olt/${currentOlt}/mass-fault`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({slot:2, port:1, scenario, count}) });
  loadState();
}

async function resetLab() {
  await fetch(`/api/olt/${currentOlt}/reset`, { method: 'POST' });
  loadState();
}

async function runPreset(cmds) {
  const res = await fetch(`/api/olt/${currentOlt}/cli`, { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({commands: cmds}) });
  const data = await res.json();
  document.getElementById('cliOut').textContent = data.transcript;
  loadState();
}

async function quickAuth(slot, port, onuType, sn) {
  const nextId = Math.floor(Math.random() * 60) + 10;
  await runPreset(['con t', `interface gpon-olt_1/${slot}/${port}`, `onu ${nextId} type ${onuType} sn ${sn}`, 'exit', 'write']);
}

function sendCli() {
  const inp = document.getElementById('cliInput');
  if (!inp.value.trim()) return;
  const cmds = inp.value.split(';').map(s => s.trim()).filter(Boolean);
  inp.value = '';
  runPreset(cmds);
}

loadState();
setInterval(loadState, 8000);
</script>
</body>
</html>
"""


def create_web_app(stores: dict[str, OLTStateStore]) -> FastAPI:
    app = FastAPI(title="OLT ZTE C300 Virtual Lab", version="1.0.0")

    def _get(olt_id: str) -> OLTStateStore:
        if olt_id not in stores:
            raise HTTPException(status_code=404, detail=f"OLT '{olt_id}' não encontrada.")
        return stores[olt_id]

    @app.get("/", response_class=HTMLResponse)
    async def index() -> str:
        return DASHBOARD_HTML

    @app.get("/api/olts")
    async def list_olts() -> dict[str, Any]:
        return {
            "olts": [
                {
                    "olt_id": s.config.olt_id,
                    "hostname": s.config.hostname,
                    "firmware_version": s.config.firmware_version,
                    "telnet_port": s.config.telnet_port,
                    "ssh_port": s.config.ssh_port,
                    "snmp_port": s.config.snmp_port,
                }
                for s in stores.values()
            ]
        }

    @app.get("/api/olt/{olt_id}/state")
    async def get_state(olt_id: str) -> dict[str, Any]:
        s = _get(olt_id)
        return {
            "hostname": s.config.hostname,
            "firmware_version": s.config.firmware_version,
            "cards": s.get_cards(),
            "onus": s.get_onus(),
            "uncfg": s.get_uncfg_onus(),
            "logs": s.get_logs(25),
        }

    @app.post("/api/olt/{olt_id}/plug")
    async def plug_onu(olt_id: str, req: PlugONUReq) -> dict[str, Any]:
        return _get(olt_id).plug_uncfg_onu(req.slot, req.port, req.sn, req.onu_type)

    @app.post("/api/olt/{olt_id}/fault")
    async def inject_fault(olt_id: str, req: FaultReq) -> dict[str, Any]:
        ok, msg = _get(olt_id).inject_fault(req.slot, req.port, req.onu_id, req.scenario)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        return {"ok": True, "message": msg}

    @app.post("/api/olt/{olt_id}/mass-fault")
    async def inject_mass_fault(olt_id: str, req: MassFaultReq) -> dict[str, Any]:
        store = _get(olt_id)
        onus = store.get_onus(req.slot, req.port)
        affected = 0
        for o in onus:
            if affected >= req.count:
                break
            if req.scenario in ("los", "dyinggasp") and o["phase_state"] != "working":
                continue
            store.inject_fault(o["slot"], o["port"], o["onu_id"], req.scenario)
            affected += 1
        store.log_event("CRITICAL" if req.scenario != "working" else "INFO", f"Evento em massa PON 1/{req.slot}/{req.port}: {req.scenario} em {affected} ONUs")
        return {"ok": True, "affected": affected, "scenario": req.scenario}

    @app.post("/api/olt/{olt_id}/reset")
    async def reset_olt(olt_id: str) -> dict[str, Any]:
        _get(olt_id).reset_lab()
        return {"ok": True}

    @app.post("/api/olt/{olt_id}/cli")
    async def exec_cli(olt_id: str, req: CLIReq) -> dict[str, Any]:
        session = CLISession(store=_get(olt_id), mode="priv")
        lines: list[str] = []
        for cmd in req.commands:
            prompt = session.prompt
            out, closed = session.execute(cmd)
            lines.append(f"{prompt}{cmd}")
            if out:
                lines.append(out)
            if closed:
                break
        return {"transcript": "\n".join(lines)}

    @app.get("/api/alerts")
    async def list_alerts() -> dict[str, Any]:
        return {"alerts": list(reversed(RECEIVED_ALERTS[-30:]))}

    @app.post("/api/alerts/webhook")
    async def receive_zabbix_alert(req: AlertWebhookReq) -> dict[str, Any]:
        payload = req.model_dump()
        delivered = _dispatch_external_alert(payload)
        entry = {
            **payload,
            "received_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "delivered": delivered,
        }
        RECEIVED_ALERTS.append(entry)
        for s in stores.values():
            if s.config.hostname == req.host:
                s.log_event("ALERT", f"[ZABBIX {req.status}] {req.trigger} (valor={req.value}) -> {', '.join(delivered) or 'painel'}")
        return {"ok": True, "delivered": delivered}

    return app
