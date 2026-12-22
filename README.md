# OLT ZTE C300 — Virtual Lab (Digital Twin + Zabbix & Grafana)

Laboratório local que **simula duas OLTs GPON ZTE C300 ao mesmo tempo** — nas versões **`V1.2.5P3`** e **`V2.1.0`** — com **100 ONUs Huawei**, acesso real via **Telnet, SSH e SNMP v2c**, um **painel web interativo** para simular quedas de fibra/energia e integração pronta com **Zabbix 7.0 + Grafana 11.3** para monitoramento e alertas.

> **Para que serve?** Praticar comandos de OLT, testar automações (Netmiko/Paramiko/SNMP), validar triggers de queda em massa no Zabbix e estudar monitoramento de redes ópticas **sem precisar de equipamento físico**.

---

## Como funciona (em 30 segundos)

1. Você roda **um único comando Python (`main.py`)**.
2. Ele liga **duas OLTs virtuais** no seu computador (cada uma com seu próprio banco SQLite recriado automaticamente com **100 ONUs Huawei** no padrão `70-10-10-10`):
   - **70 ONUs** com sinal bom (`working`, `rx > -27 dBm`)
   - **10 ONUs** com sinal degradado (`working`, `rx <= -27 dBm`)
   - **10 ONUs** em **LOS** (simula fibra rompida)
   - **10 ONUs** em **DyingGasp** (simula falta de energia no cliente)
3. Você acessa as OLTs como se fossem reais:
   - Pelo **navegador**: `http://127.0.0.1:8088` (painel web + terminal CLI + botões de falha/queda em massa)
   - Pelo **SSH / Telnet** (terminal, PuTTY, Netmiko, etc.)
   - Pelo **SNMP v2c** (snmpwalk, Zabbix, Prometheus/scripts)
4. *(Opcional)* Com **Docker**, você sobe **Zabbix 7.0 + Grafana 11.3 + PostgreSQL 16** já pré-configurados para coletar SNMP das duas OLTs e disparar alertas automáticos (Webhook / Telegram / WhatsApp).

```mermaid
flowchart LR
    U["Você / Scripts / NOC"] -->|Navegador :8088| W["Painel Web (FastAPI)"]
    U -->|SSH :2225 / :2221| S["CLI Engine (ZXR10)"]
    U -->|Telnet :2325 / :2321| S
    W --> DB1[("SQLite v125 / v210")]
    S --> DB1
    SNMP["Agente SNMP v2c\n:1165/udp e :1161/udp"] --> DB1
    Z["Zabbix 7.0\n(:8081)"] -->|SNMP Polling| SNMP
    Z -->|Webhook Alerta| W
    W -.->|Opcional| MSG["Telegram / WhatsApp"]
    G["Grafana 11.3\n(:3000)"] -->|Plugin Zabbix| Z
```

---

## Como rodar rápido (Passo a Passo)

### Pré-requisitos
- **Python 3.10+** (obrigatório)
- **Git** (opcional, para clonar)
- **Docker + Docker Compose** *(opcional — só se quiser subir Zabbix + Grafana)*

---

### No Linux (Ubuntu / Debian / etc.)

```bash
# 1. Clonar o repositório
git clone https://github.com/LolyalOne/olt-c300-lab.git
cd olt-c300-lab

# 2. Criar ambiente virtual e instalar dependências
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 3. Subir as duas OLTs virtuais + Painel Web
python main.py
```

Pronto! Abra **`http://127.0.0.1:8088`** no navegador.

---

### No Windows (PowerShell)

```powershell
# 1. Clonar o repositório
git clone https://github.com/LolyalOne/olt-c300-lab.git
cd olt-c300-lab

# 2. Criar ambiente virtual e instalar dependências
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 3. Subir as duas OLTs virtuais + Painel Web
python main.py
```

> **Dica no Windows:** se o PowerShell bloquear o `Activate.ps1`, rode uma vez:
> `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
> ou execute direto sem ativar o venv: `.\.venv\Scripts\python.exe main.py`.

Pronto! Abra **`http://127.0.0.1:8088`** no navegador.

---

### Testando o acesso (depois que o `main.py` estiver rodando)

**Credenciais padrão do laboratório:** usuário `zte` · senha `zte` · community SNMP `public`

| Instância | Versão | Telnet | SSH | SNMP v2c (UDP) | Painel Web |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **`OLT-C300-V125`** | `V1.2.5P3` | `2325` | `2225` | `1165` | `http://127.0.0.1:8088` |
| **`OLT-C300-V210`** | `V2.1.0` | `2321` | `2221` | `1161` | `http://127.0.0.1:8088` |

**Exemplos rápidos em outro terminal:**
```bash
# SSH interativo na V1.2.5P3
ssh zte@127.0.0.1 -p 2225

# SSH executando 1 comando direto na V2.1.0
ssh zte@127.0.0.1 -p 2221 "show card"

# Telnet na V1.2.5P3
telnet 127.0.0.1 2325
```

---

### (Opcional) Subindo Zabbix 7.0 + Grafana 11.3 com Docker

Mantenha o `python main.py` rodando em um terminal e abra **outro terminal**:

```bash
cd monitoring
docker compose up -d
python3 provision_zabbix_grafana.py   # no Windows: python provision_zabbix_grafana.py
```

Acessos padrão do stack de monitoramento:
- **Zabbix 7.0:** `http://127.0.0.1:8081` — usuário `Admin` · senha `zabbix`
- **Grafana 11.3:** `http://127.0.0.1:3000` — usuário `admin` · senha `admin123`

Para testar o fluxo completo (coleta SNMP → queda em massa de `-15 ONUs` na `OLT-C300-V125` → disparo do webhook de alerta → restauração automática):
```bash
python3 test_alert_flow.py   # no Windows: python test_alert_flow.py
```

---

## Detalhamento Técnico

### Estrutura do Projeto

```text
olt-c300-lab/
├── main.py                           # Entrypoint unificado (Telnet + SSH + SNMP + Painel Web)
├── core.py                           # Estado persistente SQLite, seed 70-10-10-10 e regras GPON
├── cli_engine.py                     # Motor CLI ZXR10 ROS compatível com V1.2.5P3 e V2.1.0
├── servers.py                        # Servidores assíncronos Telnet (IAC stripping) e SSH (asyncssh)
├── snmp_agent.py                     # Agente SNMP v2c UDP em Python puro (ASN.1 BER)
├── web_panel.py                      # Painel FastAPI, injeção de falhas, CLI web e webhook de alertas
├── requirements.txt                  # Dependências Python
├── alerts.env.example                # Modelo de variáveis para alertas Telegram/WhatsApp
├── monitoring/
│   ├── docker-compose.yml            # PostgreSQL 16 + Zabbix Server/Web 7.0 + Grafana 11.3
│   ├── provision_zabbix_grafana.py   # Provisionamento automático (hosts, itens, triggers, webhook, dashboard)
│   └── test_alert_flow.py            # Teste end-to-end de queda em massa e disparo de alerta
└── re_firmware/                      # Scripts de estudo/engenharia reversa PowerPC e500v2 (Docker isolado)
```

---

### Arquitetura das Placas e Topologia Simulada (`core.py`)

Cada instância virtual inicializa um chassi C300 realista no SQLite (`data/c300_v125.db` e `data/c300_v210.db`, criados automaticamente no primeiro boot):

| Rack/Shelf/Slot | CfgType | RealType | Portas | Função | Status |
| :---: | :---: | :---: | :---: | :--- | :---: |
| `1/1/2` | `GTGH` | `GTGHG` | `16` | Placa GPON principal (ONUs seed em portas `1..4`, 25/PON) | `INSERVICE` |
| `1/1/3` | `GTGO` | `GTGOG` | `8` | Placa GPON secundária | `INSERVICE` |
| `1/1/10` | `SCXN` | `SCXN` | `4` | Placa de controle ativa | `INSERVICE` |
| `1/1/11` | `SCXN` | `SCXN` | `4` | Placa de controle redundante | `STANDBY` |
| `1/1/19–20` | `PRWH` | `PRWH` | `0` | Alimentação | `INSERVICE` |
| `1/1/21` | `HUTQ` | `HUTQ` | `4` | Uplink | `INSERVICE` |

**Codificação de `ifIndex` GPON (`encode_pon_ifindex`):**
```python
(0x10 << 24) | (shelf << 16) | (slot << 8) | port
```

**Códigos de estado de fase SNMP (`1.3.6.1.4.1.3902.1012.3.28.2.1.4`):**
`logging=0`, `los=1`, `syncMib=2`, `working=3`, `dyinggasp=4`, `authFailed=5`, `offline=6`.

---

### Comandos CLI Suportados (`cli_engine.py`)

Suporta modos `user` (`>`), `priv` (`#`), `config` (`(config)#`), `gpon_olt` (`(config-if)#`), `gpon_onu` (`(config-if)#`) e `pon_onu_mng` (`(gpon-onu-mng)#`).

- **Navegação / Geral:** `enable`, `configure terminal`, `exit`, `end`, `write`, `hostname <nome>`, `?`, `quit` / `logout`
- **Diagnóstico (`show`):**
  - `show version` · `show card` · `show running-config`
  - `show gpon onu uncfg` *(formato `V1.2.5P3` ou tabela `V2.1.0`)*
  - `show gpon onu state [gpon-olt_1/2/1]`
  - `show gpon onu detail-info gpon-onu_1/2/1:1`
  - `show pon power attenuation gpon-onu_1/2/1:1`
  - `show pon power onu-rx [gpon-olt_1/2/1]`
- **Provisionamento:**
  - `interface gpon-olt_1/2/1` → `onu <id> type <MODELO> sn <SN>` / `no onu <id>`
  - `interface gpon-onu_1/2/1:1` → `name` / `description` / `tcont` / `gemport` / `service-port` / `switchport`
  - `pon-onu-mng gpon-onu_1/2/1:1` → `service` / `reboot` / `vlan` / `wan-ip` / `interface` / `security-mgmt`

> **Dica:** o servidor Telnet remove bytes de negociação `IAC` para funcionar limpo com **PuTTY**, **Netmiko** e clientes padrão. O servidor SSH (`asyncssh`) gera automaticamente a chave `data/olt_ssh_host_ed25519` e também aceita execução de comando único (`ssh zte@127.0.0.1 -p 2225 "show card"`).

---

### Agente SNMP v2c e OIDs Implementados (`snmp_agent.py`)

Implementado em **Python puro (ASN.1 BER)** sobre UDP assíncrono, suportando `GET` (`0xA0`), `GETNEXT` (`0xA1`) e `GETBULK` (`0xA5`, limitado a 30 repetições).

**OIDs padrão de sistema:**
- `1.3.6.1.2.1.1.1.0` — `sysDescr` (`ZTE ZXA10 C300 <versao> Virtual OLT Lab`)
- `1.3.6.1.2.1.1.3.0` — `sysUpTime` (`TimeTicks`)
- `1.3.6.1.2.1.1.5.0` — `sysName` (`OLT-C300-V125` / `OLT-C300-V210`)

**OIDs ZTE por ONU (`<ifidx>` codificado + `<onu_id>`):**
- `1.3.6.1.4.1.3902.1012.3.28.1.1.2.<ifidx>.<onu_id>` — Nome da ONU
- `1.3.6.1.4.1.3902.1012.3.28.1.1.5.<ifidx>.<onu_id>` — Serial Number (`HWTC...`)
- `1.3.6.1.4.1.3902.1012.3.28.2.1.4.<ifidx>.<onu_id>` — Fase (`0..6`)
- `1.3.6.1.4.1.3902.1012.3.50.12.1.1.10.<ifidx>.<onu_id>.1` — Potência RX óptica (`dBm * 100`, ou `-4000` se offline)

**Contadores agregados (para triggers rápidos no Zabbix/Grafana):**
- `1.3.6.1.4.1.3902.1012.3.28.99.1.0` — Total de ONUs autorizadas
- `1.3.6.1.4.1.3902.1012.3.28.99.2.0` — Conectadas (`working`)
- `1.3.6.1.4.1.3902.1012.3.28.99.3.0` — Em `LOS`
- `1.3.6.1.4.1.3902.1012.3.28.99.4.0` — Em `DyingGasp`
- `1.3.6.1.4.1.3902.1012.3.28.99.5.0` — Sinal degradado (`<= -27 dBm`)
- `1.3.6.1.4.1.3902.1012.3.28.99.6.0` — Sinal bom (`> -27 dBm`)

---

### Painel Web e Alertas Externos (`web_panel.py`)

O painel em `http://127.0.0.1:8088` permite:
- Alternar entre `OLT-C300-V125` e `OLT-C300-V210`
- Filtrar ONUs (`Todas`, `Sinal Bom`, `Degradado`, `LOS`, `DyingGasp`)
- **Plugar nova ONU (`HWTC`)** para aparecer em `show gpon onu uncfg`
- Injetar falhas individuais (`los`, `dyinggasp`, `degraded`, `working`)
- Disparar **Queda em Massa (`-15 ONUs` na PON 1)** e **Restaurar PON 1**
- **Resetar Lab** para o baseline `70-10-10-10`
- Executar comandos no **CLI Web** e acompanhar o **log de alertas** recebidos do Zabbix

**Envio opcional para Telegram / WhatsApp Webhook:**
Exporte as variáveis abaixo antes de rodar `python main.py` (veja `alerts.env.example`):
- `ALERT_TELEGRAM_BOT_TOKEN`
- `ALERT_TELEGRAM_CHAT_ID`
- `ALERT_WHATSAPP_WEBHOOK_URL`

*(No Linux, o painel também lê `/opt/olt-c300-lab/alerts.env` se existir.)*

**Principais endpoints REST usados pelo painel / testes:**
- `POST /api/olt/{olt_id}/mass-fault` — `{"slot": 2, "port": 1, "scenario": "los", "count": 15}`
- `POST /api/olt/{olt_id}/reset` — restaura o seed `70-10-10-10`
- `GET /api/alerts` — lista alertas recebidos via webhook do Zabbix

---

### Diretório `re_firmware/` (Estudo PowerPC `e500v2`)

Contém scripts experimentais de análise e auto-stubbing de binários PowerPC `e500v2` (`find_hw_funcs.py`, `patch_and_test.py`, `gdb_find_crash.py`, `auto_stub_loop.py`, `auto_stub_master.py`) e `Dockerfile.real_olt`.

> **Aviso de segurança e legalidade:**
> - **Nenhum firmware proprietário** é distribuído neste repositório (`*.mvr` está no `.gitignore`).
> - Qualquer teste de emulação em `re_firmware/` deve ser executado **sempre em rede `bridge` isolada do Docker** — nunca use `--network=host`.

---

### Problemas Comuns (Troubleshooting)

- **Zabbix não consegue consultar SNMP do host (`host.docker.internal`):**
  - No Windows/macOS com Docker Desktop, `host.docker.internal` funciona automaticamente.
  - No Linux, o `docker-compose.yml` já define `host.docker.internal:host-gateway`; certifique-se de que o firewall (`ufw`/`iptables`) libera UDP `1161` e `1165` para a bridge do Docker.
- **Porta já em uso (`8088`, `2225`, `2221`, `2325`, `2321`, `1165`, `1161`):** encerre a instância anterior do `main.py` ou ajuste as portas em `main.py` (e no `monitoring/provision_zabbix_grafana.py` se mudar SNMP).
- **Quer zerar completamente as ONUs:** pare o `main.py`, apague `data/c300_v125.db` e `data/c300_v210.db` (ou use o botão **Resetar Lab** no painel) e inicie novamente.

---

### Nota de Privacidade & Segurança
Este repositório contém apenas código, automações e documentação sanitizados para laboratório e estudo. Credenciais de servidores, chaves, bancos de dados locais e imagens de firmware são ignorados pelo `.gitignore`.
