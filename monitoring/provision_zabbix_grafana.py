"""Provisiona automaticamente Zabbix 7.0 (Hosts SNMP, Triggers de queda repentina,
Webhook de envio de mensagem) e Grafana (Plugin Zabbix + Datasource + Dashboard OLT C300).
"""

from __future__ import annotations

import base64
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

ZABBIX_URL = "http://127.0.0.1:8081/api_jsonrpc.php"
ZABBIX_USER = "Admin"
ZABBIX_PASS = "zabbix"

GRAFANA_URL = "http://127.0.0.1:3000"
GRAFANA_USER = "admin"
GRAFANA_PASS = "admin123"

OLT_HOSTS = [
    {"name": "OLT-C300-V125", "snmp_port": "1165", "desc": "ZTE ZXA10 C300 V1.2.5P3 Virtual"},
    {"name": "OLT-C300-V210", "snmp_port": "1161", "desc": "ZTE ZXA10 C300 V2.1.0 Virtual"},
]

SNMP_ITEMS = [
    ("Total ONUs Autorizadas", "olt.onus.total", "1.3.6.1.4.1.3902.1012.3.28.99.1.0"),
    ("Clientes Conectados (Working)", "olt.onus.working", "1.3.6.1.4.1.3902.1012.3.28.99.2.0"),
    ("ONUs em LOS (Fibra Rompida)", "olt.onus.los", "1.3.6.1.4.1.3902.1012.3.28.99.3.0"),
    ("ONUs em DyingGasp (Sem Energia)", "olt.onus.dyinggasp", "1.3.6.1.4.1.3902.1012.3.28.99.4.0"),
    ("ONUs Sinal Degradado (<= -27dBm)", "olt.onus.degraded", "1.3.6.1.4.1.3902.1012.3.28.99.5.0"),
    ("ONUs Sinal Bom (> -27dBm)", "olt.onus.good", "1.3.6.1.4.1.3902.1012.3.28.99.6.0"),
]


def zbx_call(method: str, params: Any, token: str | None = None) -> Any:
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    headers = {"Content-Type": "application/json-rpc"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(ZABBIX_URL, data=json.dumps(payload).encode("utf-8"), headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "error" in data:
        raise RuntimeError(f"Zabbix API error in {method}: {data['error']}")
    return data["result"]


def wait_for_zabbix(timeout_s: int = 180) -> str:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            token = zbx_call("user.login", {"username": ZABBIX_USER, "password": ZABBIX_PASS})
            print("[OK] Zabbix API online e autenticado.")
            return str(token)
        except Exception:
            time.sleep(3)
    raise TimeoutError("Zabbix API não ficou disponível a tempo.")


def gf_req(method: str, path: str, body: Any = None) -> Any:
    auth = base64.b64encode(f"{GRAFANA_USER}:{GRAFANA_PASS}".encode()).decode()
    headers = {"Authorization": f"Basic {auth}", "Content-Type": "application/json"}
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"{GRAFANA_URL}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Grafana HTTP {e.code} on {method} {path}: {err_body}") from e


def wait_for_grafana(timeout_s: int = 120) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            res = gf_req("GET", "/api/health")
            if res.get("database") == "ok":
                print("[OK] Grafana online.")
                return
        except Exception:
            time.sleep(3)
    raise TimeoutError("Grafana não ficou disponível a tempo.")


def provision_zabbix(token: str) -> None:
    # 1. Host Group
    groups = zbx_call("hostgroup.get", {"filter": {"name": ["OLTs ZTE C300"]}}, token)
    if groups:
        gid = groups[0]["groupid"]
    else:
        gid = zbx_call("hostgroup.create", {"name": "OLTs ZTE C300"}, token)["groupids"][0]
    print(f"[ZBX] Host group 'OLTs ZTE C300' -> id={gid}")

    # 2. Hosts + SNMP Items + Triggers
    for h in OLT_HOSTS:
        existing = zbx_call("host.get", {"filter": {"host": [h["name"]]}, "selectInterfaces": "extend"}, token)
        if existing:
            hostid = existing[0]["hostid"]
            ifaceid = existing[0]["interfaces"][0]["interfaceid"]
        else:
            res = zbx_call(
                "host.create",
                {
                    "host": h["name"],
                    "name": h["name"],
                    "description": h["desc"],
                    "groups": [{"groupid": gid}],
                    "interfaces": [
                        {
                            "type": 2,  # SNMP
                            "main": 1,
                            "useip": 0,
                            "ip": "",
                            "dns": "host.docker.internal",
                            "port": h["snmp_port"],
                            "details": {"version": 2, "bulk": 1, "community": "public"},
                        }
                    ],
                },
                token,
            )
            hostid = res["hostids"][0]
            ifaceid = zbx_call("hostinterface.get", {"hostids": [hostid]}, token)[0]["interfaceid"]
        print(f"[ZBX] Host {h['name']} -> hostid={hostid}, interfaceid={ifaceid}")

        # Items
        cur_items = {it["key_"]: it["itemid"] for it in zbx_call("item.get", {"hostids": [hostid]}, token)}
        for name, key, oid in SNMP_ITEMS:
            if key not in cur_items:
                zbx_call(
                    "item.create",
                    {
                        "name": name,
                        "key_": key,
                        "hostid": hostid,
                        "type": 20,  # SNMP agent
                        "snmp_oid": oid,
                        "value_type": 3,  # Numeric unsigned
                        "interfaceid": ifaceid,
                        "delay": "15s",
                    },
                    token,
                )

        # Triggers for sudden client connection drop / mass LOS / mass DyingGasp
        cur_triggers = {t["description"] for t in zbx_call("trigger.get", {"hostids": [hostid]}, token)}
        triggers_spec = [
            (
                f"Mudança repentina de clientes conectados em {h['name']} (queda >= 5 ONUs)",
                f"change(/{h['name']}/olt.onus.working)<=-5",
                f"last(/{h['name']}/olt.onus.working)>=78",
                4,  # High
            ),
            (
                f"Aumento súbito de ONUs em LOS (Fibra Rompida) em {h['name']} (>= 5)",
                f"change(/{h['name']}/olt.onus.los)>=5",
                f"last(/{h['name']}/olt.onus.los)<=12",
                4,  # High
            ),
            (
                f"Aumento súbito de ONUs em DyingGasp (Energia) em {h['name']} (>= 5)",
                f"change(/{h['name']}/olt.onus.dyinggasp)>=5",
                f"last(/{h['name']}/olt.onus.dyinggasp)<=12",
                3,  # Average
            ),
        ]
        for desc, expr, rec_expr, prio in triggers_spec:
            if desc not in cur_triggers:
                zbx_call(
                    "trigger.create",
                    {
                        "description": desc,
                        "expression": expr,
                        "recovery_mode": 1,  # Recovery expression
                        "recovery_expression": rec_expr,
                        "priority": prio,
                    },
                    token,
                )
        print(f"[ZBX] Itens (6) e Triggers (3) garantidos para {h['name']}.")

    # 3. Webhook Media Type for instant message alerts (Panel + Telegram/WhatsApp bridge)
    mt_name = "Alerta OLT C300 (Webhook / Telegram / WhatsApp)"
    mts = zbx_call("mediatype.get", {"filter": {"name": [mt_name]}}, token)
    webhook_js = """
var params = JSON.parse(value);
var req = new HttpRequest();
req.addHeader('Content-Type: application/json');
var payload = JSON.stringify({
  host: params.host,
  trigger: params.trigger,
  status: params.status,
  severity: params.severity,
  value: params.value,
  event_time: params.event_time,
  message: params.message
});
var resp = req.post('http://host.docker.internal:8088/api/alerts/webhook', payload);
if (req.getStatus() < 200 || req.getStatus() >= 300) {
  throw 'Webhook HTTP ' + req.getStatus() + ': ' + resp;
}
return 'OK';
""".strip()

    if mts:
        mtid = mts[0]["mediatypeid"]
    else:
        mtid = zbx_call(
            "mediatype.create",
            {
                "name": mt_name,
                "type": 4,  # Webhook
                "status": 0,  # Enabled
                "script": webhook_js,
                "timeout": "15s",
                "parameters": [
                    {"name": "host", "value": "{HOST.NAME}"},
                    {"name": "trigger", "value": "{TRIGGER.NAME}"},
                    {"name": "status", "value": "{TRIGGER.STATUS}"},
                    {"name": "severity", "value": "{TRIGGER.SEVERITY}"},
                    {"name": "value", "value": "{ITEM.LASTVALUE}"},
                    {"name": "event_time", "value": "{EVENT.TIME}"},
                    {"name": "message", "value": "{ALERT.MESSAGE}"},
                ],
                "message_templates": [
                    {
                        "eventsource": 0,
                        "recovery": 0,
                        "subject": "🚨 ALERTA OLT {HOST.NAME}: {TRIGGER.NAME}",
                        "message": "🚨 ALERTA CRÍTICO OLT {HOST.NAME}\nEvento: {TRIGGER.NAME}\nValor atual: {ITEM.LASTVALUE}\nSeveridade: {TRIGGER.SEVERITY}\nHorário: {EVENT.DATE} {EVENT.TIME}",
                    },
                    {
                        "eventsource": 0,
                        "recovery": 1,
                        "subject": "✅ NORMALIZADO OLT {HOST.NAME}: {TRIGGER.NAME}",
                        "message": "✅ NORMALIZADO OLT {HOST.NAME}\nEvento: {TRIGGER.NAME}\nValor atual: {ITEM.LASTVALUE}\nHorário: {EVENT.RECOVERY.DATE} {EVENT.RECOVERY.TIME}",
                    },
                ],
            },
            token,
        )["mediatypeids"][0]
    print(f"[ZBX] Media Type '{mt_name}' -> id={mtid}")

    # Attach media to Admin user
    admin = zbx_call("user.get", {"filter": {"username": [ZABBIX_USER]}, "selectMedias": "extend"}, token)[0]
    admin_id = admin["userid"]
    has_media = any(m.get("mediatypeid") == mtid for m in admin.get("medias", []))
    if not has_media:
        medias = [
            {
                "mediatypeid": m["mediatypeid"],
                "sendto": m["sendto"],
                "active": int(m["active"]),
                "severity": int(m["severity"]),
                "period": m["period"],
            }
            for m in admin.get("medias", [])
        ]
        medias.append({"mediatypeid": mtid, "sendto": "olt-alerts", "active": 0, "severity": 63, "period": "1-7,00:00-24:00"})
        zbx_call("user.update", {"userid": admin_id, "medias": medias}, token)
        print("[ZBX] Media vinculada ao usuário Admin.")

    # 4. Trigger Action
    act_name = "Notificar Mudança Repentina OLT C300"
    acts = zbx_call("action.get", {"filter": {"name": [act_name]}}, token)
    if not acts:
        zbx_call(
            "action.create",
            {
                "name": act_name,
                "eventsource": 0,  # Trigger
                "status": 0,  # Enabled
                "esc_period": "1m",
                "filter": {
                    "evaltype": 0,
                    "conditions": [{"conditiontype": 0, "operator": 0, "value": gid}],  # Host group = OLTs ZTE C300
                },
                "operations": [
                    {
                        "operationtype": 0,  # Send message
                        "opmessage_usr": [{"userid": admin_id}],
                        "opmessage": {"default_msg": 1, "mediatypeid": mtid},
                    }
                ],
                "recovery_operations": [
                    {
                        "operationtype": 11,  # Notify all involved
                        "opmessage": {"default_msg": 1},
                    }
                ],
            },
            token,
        )
        print(f"[ZBX] Action '{act_name}' criada e ativada.")


def provision_grafana() -> None:
    # 1. Enable Zabbix plugin app
    gf_req("POST", "/api/plugins/alexanderzobnin-zabbix-app/settings", {"enabled": True})
    print("[GF] Plugin alexanderzobnin-zabbix-app habilitado.")

    # 2. Create/Update Zabbix Datasource
    ds_name = "Zabbix OLT C300"
    dss = gf_req("GET", "/api/datasources")
    existing = next((d for d in dss if d.get("name") == ds_name), None)
    ds_payload = {
        "name": ds_name,
        "type": "alexanderzobnin-zabbix-datasource",
        "access": "proxy",
        "url": "http://zabbix-web:8080/api_jsonrpc.php",
        "isDefault": True,
        "jsonData": {
            "username": ZABBIX_USER,
            "authType": "userLogin",
            "trends": True,
            "trendsFrom": "7d",
            "trendsRange": "4d",
            "cacheTTL": "1m",
        },
        "secureJsonData": {
            "password": ZABBIX_PASS,
        },
    }
    if existing:
        ds_uid = existing["uid"]
        gf_req("PUT", f"/api/datasources/{existing['id']}", ds_payload)
    else:
        created = gf_req("POST", "/api/datasources", ds_payload)
        ds_uid = created["datasource"]["uid"]
    print(f"[GF] Datasource '{ds_name}' configurado (uid={ds_uid}).")

    # 3. Create Dashboard for OLT C300 V1.2.5 & V2.1.0
    def zbx_target(ref: str, host: str, item_pattern: str) -> dict[str, Any]:
        return {
            "refId": ref,
            "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
            "queryType": "0",
            "group": {"filter": "OLTs ZTE C300"},
            "host": {"filter": host},
            "item": {"filter": item_pattern},
            "options": {"showDisabledItems": False, "skipEmptyValues": False},
        }

    dashboard = {
        "dashboard": {
            "uid": "olt-c300-gpon-lab",
            "title": "OLT ZTE C300 — Monitoramento GPON (V1.2.5 & V2.1.0)",
            "tags": ["olt", "zte", "c300", "gpon", "zabbix"],
            "timezone": "browser",
            "refresh": "15s",
            "time": {"from": "now-1h", "to": "now"},
            "panels": [
                {
                    "id": 1,
                    "type": "stat",
                    "title": "V1.2.5P3 — Clientes Conectados (Working)",
                    "gridPos": {"x": 0, "y": 0, "w": 6, "h": 4},
                    "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
                    "targets": [zbx_target("A", "OLT-C300-V125", "Clientes Conectados (Working)")],
                    "fieldConfig": {"defaults": {"color": {"mode": "thresholds"}, "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "yellow", "value": 70}, {"color": "green", "value": 78}]}}},
                },
                {
                    "id": 2,
                    "type": "stat",
                    "title": "V1.2.5P3 — LOS / DyingGasp",
                    "gridPos": {"x": 6, "y": 0, "w": 6, "h": 4},
                    "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
                    "targets": [
                        zbx_target("A", "OLT-C300-V125", "ONUs em LOS (Fibra Rompida)"),
                        zbx_target("B", "OLT-C300-V125", "ONUs em DyingGasp (Sem Energia)"),
                    ],
                },
                {
                    "id": 3,
                    "type": "stat",
                    "title": "V2.1.0 — Clientes Conectados (Working)",
                    "gridPos": {"x": 12, "y": 0, "w": 6, "h": 4},
                    "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
                    "targets": [zbx_target("A", "OLT-C300-V210", "Clientes Conectados (Working)")],
                    "fieldConfig": {"defaults": {"color": {"mode": "thresholds"}, "thresholds": {"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "yellow", "value": 70}, {"color": "green", "value": 78}]}}},
                },
                {
                    "id": 4,
                    "type": "stat",
                    "title": "V2.1.0 — LOS / DyingGasp",
                    "gridPos": {"x": 18, "y": 0, "w": 6, "h": 4},
                    "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
                    "targets": [
                        zbx_target("A", "OLT-C300-V210", "ONUs em LOS (Fibra Rompida)"),
                        zbx_target("B", "OLT-C300-V210", "ONUs em DyingGasp (Sem Energia)"),
                    ],
                },
                {
                    "id": 5,
                    "type": "timeseries",
                    "title": "OLT-C300-V125 — Histórico de Clientes (Bom / Degradado / LOS / DyingGasp)",
                    "gridPos": {"x": 0, "y": 4, "w": 12, "h": 9},
                    "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
                    "targets": [
                        zbx_target("A", "OLT-C300-V125", "Clientes Conectados (Working)"),
                        zbx_target("B", "OLT-C300-V125", "ONUs Sinal Degradado (<= -27dBm)"),
                        zbx_target("C", "OLT-C300-V125", "ONUs em LOS (Fibra Rompida)"),
                        zbx_target("D", "OLT-C300-V125", "ONUs em DyingGasp (Sem Energia)"),
                    ],
                },
                {
                    "id": 6,
                    "type": "timeseries",
                    "title": "OLT-C300-V210 — Histórico de Clientes (Bom / Degradado / LOS / DyingGasp)",
                    "gridPos": {"x": 12, "y": 4, "w": 12, "h": 9},
                    "datasource": {"type": "alexanderzobnin-zabbix-datasource", "uid": ds_uid},
                    "targets": [
                        zbx_target("A", "OLT-C300-V210", "Clientes Conectados (Working)"),
                        zbx_target("B", "OLT-C300-V210", "ONUs Sinal Degradado (<= -27dBm)"),
                        zbx_target("C", "OLT-C300-V210", "ONUs em LOS (Fibra Rompida)"),
                        zbx_target("D", "OLT-C300-V210", "ONUs em DyingGasp (Sem Energia)"),
                    ],
                },
            ],
        },
        "overwrite": True,
    }
    gf_req("POST", "/api/dashboards/db", dashboard)
    print("[GF] Dashboard 'OLT ZTE C300 — Monitoramento GPON' criado com sucesso!")


def main() -> None:
    token = wait_for_zabbix()
    provision_zabbix(token)
    wait_for_grafana()
    provision_grafana()
    print("\n[DONE] Zabbix + Grafana + Webhook de Alertas 100% provisionados!")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        sys.exit(1)
