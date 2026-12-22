"""Valida coleta SNMP no Zabbix, simula queda em massa (-15 ONUs) e confirma disparo do alerta."""

from __future__ import annotations

import json
import time
import urllib.request


def zbx(method: str, params: dict, token: str | None = None):
    headers = {"Content-Type": "application/json-rpc"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        "http://127.0.0.1:8081/api_jsonrpc.php",
        data=json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode(),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())["result"]


def main() -> None:
    tok = zbx("user.login", {"username": "Admin", "password": "zabbix"})
    hosts = zbx("host.get", {"filter": {"host": ["OLT-C300-V125", "OLT-C300-V210"]}, "output": ["hostid", "host"]}, tok)
    hmap = {h["hostid"]: h["host"] for h in hosts}
    items = zbx("item.get", {"hostids": list(hmap.keys()), "output": ["hostid", "key_", "lastvalue", "error"]}, tok)
    print("=== BASELINE SNMP COLETADO PELO ZABBIX ===")
    for it in sorted(items, key=lambda x: (hmap[x["hostid"]], x["key_"])):
        print(f"  {hmap[it['hostid']]:14s} | {it['key_']:18s} = {it['lastvalue']} | err={it['error'] or 'OK'}")

    print("\n=== SIMULANDO QUEDA EM MASSA (-15 ONUs LOS na OLT-C300-V125) ===")
    req = urllib.request.Request(
        "http://127.0.0.1:8088/api/olt/v125/mass-fault",
        data=json.dumps({"slot": 2, "port": 1, "scenario": "los", "count": 15}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as r:
        print("  Mass-fault:", r.read().decode())

    print("  Aguardando próximo poll SNMP + disparo de trigger/webhook (22s)...")
    time.sleep(22)

    with urllib.request.urlopen("http://127.0.0.1:8088/api/alerts", timeout=10) as r:
        alerts = json.loads(r.read())["alerts"]
    print(f"\n=== ALERTAS RECEBIDOS VIA WEBHOOK DO ZABBIX: {len(alerts)} ===")
    for a in alerts[:6]:
        print(f"  [{a['received_at']}] {a['status']} | {a['host']} | {a['trigger']} | valor={a['value']}")

    print("\n=== RESTAURANDO OLT-C300-V125 PARA BASELINE 70-10-10-10 ===")
    req_r = urllib.request.Request("http://127.0.0.1:8088/api/olt/v125/reset", method="POST")
    with urllib.request.urlopen(req_r, timeout=10) as r:
        print("  Reset:", r.read().decode())


if __name__ == "__main__":
    main()
