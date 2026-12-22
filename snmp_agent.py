"""Agente SNMP v2c UDP assíncrono em Python puro (ASN.1 BER) com OIDs reais da ZTE ZXA10 C300."""

from __future__ import annotations

import asyncio
from typing import Any

from core import ONU_STATE_CODES, OLTStateStore, encode_pon_ifindex


def _encode_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    raw = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(raw)]) + raw


def _tlv(tag: int, value: bytes) -> bytes:
    return bytes([tag]) + _encode_len(len(value)) + value


def _encode_int(val: int, tag: int = 0x02) -> bytes:
    if val == 0:
        raw = b"\x00"
    elif val > 0:
        raw = val.to_bytes((val.bit_length() + 8) // 8, "big")
    else:
        nbytes = ((val + 1).bit_length() + 8) // 8
        raw = val.to_bytes(nbytes, "big", signed=True)
    return _tlv(tag, raw)


def _encode_oid(oid: tuple[int, ...]) -> bytes:
    out = bytearray([oid[0] * 40 + oid[1]])
    for arc in oid[2:]:
        if arc < 0x80:
            out.append(arc)
        else:
            chunks = []
            v = arc
            while v:
                chunks.append(v & 0x7F)
                v >>= 7
            chunks.reverse()
            for i, c in enumerate(chunks):
                out.append(c | (0x80 if i < len(chunks) - 1 else 0))
    return _tlv(0x06, bytes(out))


def _encode_value(val: Any) -> bytes:
    if val is None:
        return _tlv(0x05, b"")  # NULL
    if isinstance(val, tuple) and len(val) == 2 and val[0] == "timeticks":
        return _encode_int(int(val[1]), tag=0x43)
    if isinstance(val, tuple) and len(val) == 2 and val[0] == "endOfMibView":
        return b"\x82\x00"
    if isinstance(val, tuple) and len(val) == 2 and val[0] == "noSuchObject":
        return b"\x80\x00"
    if isinstance(val, int):
        return _encode_int(val, tag=0x02)
    return _tlv(0x04, str(val).encode("utf-8"))  # OCTET STRING


def _decode_tlv(buf: bytes, pos: int) -> tuple[int, bytes, int]:
    tag = buf[pos]
    pos += 1
    first = buf[pos]
    pos += 1
    if first < 0x80:
        length = first
    else:
        n = first & 0x7F
        length = int.from_bytes(buf[pos : pos + n], "big")
        pos += n
    val = buf[pos : pos + length]
    return tag, val, pos + length


def _decode_oid(raw: bytes) -> tuple[int, ...]:
    if not raw:
        return ()
    arcs = [raw[0] // 40, raw[0] % 40]
    val = 0
    for b in raw[1:]:
        val = (val << 7) | (b & 0x7F)
        if not (b & 0x80):
            arcs.append(val)
            val = 0
    return tuple(arcs)


def _decode_int(raw: bytes) -> int:
    return int.from_bytes(raw, "big", signed=True)


def parse_snmp_request(data: bytes) -> dict[str, Any] | None:
    try:
        tag, seq, _ = _decode_tlv(data, 0)
        if tag != 0x30:
            return None
        pos = 0
        _, ver_b, pos = _decode_tlv(seq, pos)
        _, comm_b, pos = _decode_tlv(seq, pos)
        pdu_tag, pdu_b, _ = _decode_tlv(seq, pos)
        ppos = 0
        _, req_id_b, ppos = _decode_tlv(pdu_b, ppos)
        _, err_stat_b, ppos = _decode_tlv(pdu_b, ppos)
        _, err_idx_b, ppos = _decode_tlv(pdu_b, ppos)
        _, vbl_b, _ = _decode_tlv(pdu_b, ppos)

        oids: list[tuple[int, ...]] = []
        vpos = 0
        while vpos < len(vbl_b):
            _, vb_b, vpos = _decode_tlv(vbl_b, vpos)
            _, oid_b, _ = _decode_tlv(vb_b, 0)
            oids.append(_decode_oid(oid_b))

        return {
            "version": _decode_int(ver_b),
            "community": comm_b.decode("utf-8", errors="ignore"),
            "pdu_type": pdu_tag,
            "request_id": _decode_int(req_id_b),
            "non_repeaters": _decode_int(err_stat_b),
            "max_repetitions": _decode_int(err_idx_b),
            "oids": oids,
        }
    except Exception:
        return None


def build_snmp_response(version: int, community: str, req_id: int, varbinds: list[tuple[tuple[int, ...], Any]]) -> bytes:
    vb_bytes = b"".join(_tlv(0x30, _encode_oid(oid) + _encode_value(val)) for oid, val in varbinds)
    pdu = _tlv(
        0xA2,  # GetResponse-PDU
        _encode_int(req_id) + _encode_int(0) + _encode_int(0) + _tlv(0x30, vb_bytes),
    )
    return _tlv(0x30, _encode_int(version) + _tlv(0x04, community.encode("utf-8")) + pdu)


def build_mib_table(store: OLTStateStore) -> list[tuple[tuple[int, ...], Any]]:
    """Build sorted MIB entries matching ZTE ZXA10 C300 OIDs + aggregate counters."""
    onus = store.get_onus()
    working_cnt = sum(1 for o in onus if o["phase_state"] == "working")
    good_cnt = sum(1 for o in onus if o["phase_state"] == "working" and o["rx_power"] > -27.0)
    degraded_cnt = sum(1 for o in onus if o["phase_state"] == "working" and o["rx_power"] <= -27.0)
    los_cnt = sum(1 for o in onus if o["phase_state"] == "los")
    dg_cnt = sum(1 for o in onus if o["phase_state"] == "dyinggasp")

    entries: dict[tuple[int, ...], Any] = {
        (1, 3, 6, 1, 2, 1, 1, 1, 0): f"ZTE ZXA10 C300 {store.config.firmware_version} Virtual OLT Lab",
        (1, 3, 6, 1, 2, 1, 1, 3, 0): ("timeticks", store.uptime_ticks()),
        (1, 3, 6, 1, 2, 1, 1, 5, 0): store.config.hostname,
        # Aggregate counters for fast Zabbix/Grafana triggers (1.3.6.1.4.1.3902.1012.3.28.99.*)
        (1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 99, 1, 0): len(onus),       # total ONUs
        (1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 99, 2, 0): working_cnt,     # connected (working)
        (1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 99, 3, 0): los_cnt,         # LOS
        (1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 99, 4, 0): dg_cnt,          # DyingGasp
        (1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 99, 5, 0): degraded_cnt,    # Degraded RX (<= -27 dBm)
        (1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 99, 6, 0): good_cnt,        # Good signal (> -27 dBm)
    }
    for o in onus:
        ifidx = encode_pon_ifindex(o["shelf"], o["slot"], o["port"])
        oid_num = o["onu_id"]
        # ZTE GPON ONU Name: 1.3.6.1.4.1.3902.1012.3.28.1.1.2.<ifidx>.<onu_id>
        entries[(1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 1, 1, 2, ifidx, oid_num)] = o["name"] or f"ONU-{oid_num}"
        # ZTE GPON ONU SN: 1.3.6.1.4.1.3902.1012.3.28.1.1.5.<ifidx>.<onu_id>
        entries[(1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 1, 1, 5, ifidx, oid_num)] = o["sn"]
        # ZTE GPON ONU Phase State: 1.3.6.1.4.1.3902.1012.3.28.2.1.4.<ifidx>.<onu_id>
        entries[(1, 3, 6, 1, 4, 1, 3902, 1012, 3, 28, 2, 1, 4, ifidx, oid_num)] = ONU_STATE_CODES.get(o["phase_state"], 6)
        # ZTE GPON ONU Rx Optical Power (scaled x500 + 15000 or dBm*100 integer): 1.3.6.1.4.1.3902.1012.3.50.12.1.1.10.<ifidx>.<onu_id>.1
        rx_int = int(round(o["rx_power"] * 100)) if o["phase_state"] == "working" else -4000
        entries[(1, 3, 6, 1, 4, 1, 3902, 1012, 3, 50, 12, 1, 1, 10, ifidx, oid_num, 1)] = rx_int
    return sorted(entries.items(), key=lambda kv: kv[0])


class ZTESNMPProtocol(asyncio.DatagramProtocol):
    def __init__(self, store: OLTStateStore) -> None:
        self.store = store
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        req = parse_snmp_request(data)
        if not req or req["community"] != self.store.config.snmp_community:
            return
        mib = build_mib_table(self.store)
        mib_map = dict(mib)
        pdu_type = req["pdu_type"]
        out_vbs: list[tuple[tuple[int, ...], Any]] = []

        if pdu_type == 0xA0:  # GET
            for oid in req["oids"]:
                out_vbs.append((oid, mib_map.get(oid, ("noSuchObject", None))))
        elif pdu_type == 0xA1:  # GETNEXT
            for oid in req["oids"]:
                nxt = next(((k, v) for k, v in mib if k > oid), None)
                out_vbs.append(nxt if nxt else (oid, ("endOfMibView", None)))
        elif pdu_type == 0xA5:  # GETBULK
            max_rep = max(1, min(req["max_repetitions"], 30))
            for oid in req["oids"]:
                cur = oid
                for _ in range(max_rep):
                    nxt = next(((k, v) for k, v in mib if k > cur), None)
                    if not nxt:
                        out_vbs.append((cur, ("endOfMibView", None)))
                        break
                    out_vbs.append(nxt)
                    cur = nxt[0]
        else:
            return

        resp = build_snmp_response(req["version"], req["community"], req["request_id"], out_vbs)
        if self.transport:
            self.transport.sendto(resp, addr)


async def start_snmp_server(store: OLTStateStore) -> asyncio.BaseTransport:
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: ZTESNMPProtocol(store),
        local_addr=("0.0.0.0", store.config.snmp_port),
    )
    return transport
