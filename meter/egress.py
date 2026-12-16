"""On-demand HTTPS exit checks. Addresses live only in the requesting tab."""

from concurrent.futures import ThreadPoolExecutor
import http.client
from ipaddress import ip_address
import json
import re
import ssl
import threading
import time

from .geo import local_record
from .i18n import Message
from .model import DIRECT, GPT_GROUP
from .pipe import Unavailable

TARGETS = {
    "domestic": ("myip.ipip.net", "/"),
    "primary": ("api.ip.sb", "/geoip"),
    "gpt": ("chatgpt.com", "/cdn-cgi/trace"),
}
MAX_BODY = 16384
REJECTED = ("REJECT", "REJECT-DROP")


def _text(value):
    if not isinstance(value, str) or len(value) > 160 or not value.isprintable():
        return ""
    return value.strip()


def _public(value):
    if not isinstance(value, str) or "%" in value:
        raise ValueError()
    ip = ip_address(value)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ValueError()
    return str(ip)


def parse_result(route, body):
    country = area = network = organization = ""
    asn = None
    if route == "domestic":
        # IPIP returns a one-line report in the provider's language.
        match = re.fullmatch(r"当前 IP[：:]\s*([a-fA-F0-9.:]+)\s+来自于[：:]\s*([^\r\n]+)", body.strip())
        if not match:
            raise ValueError()
        address = _public(match[1])
        parts = match[2].split()
        if parts and parts[0] == "中国":
            country = "CN"
        if len(parts) >= 3:
            area = _text(" ".join(parts[1:-1]))
            network = _text(parts[-1])
    elif route == "primary":
        info = json.loads(body)
        if not isinstance(info, dict):
            raise ValueError()
        address = _public(info.get("ip"))
        country = _text(info.get("country_code"))
        area = _text(info.get("city")) or _text(info.get("region"))
        network = _text(info.get("isp")) or _text(info.get("asn_organization"))
        asn = info.get("asn")
    elif route == "gpt":
        fields = {}
        for line in body.splitlines():
            key, sep, value = line.partition("=")
            if sep and key in ("h", "ip", "loc"):
                if key in fields:
                    raise ValueError()
                fields[key] = value
        if fields.get("h") != TARGETS[route][0]:
            raise ValueError()
        address = _public(fields.get("ip"))
        country = _text(fields.get("loc"))
        # 'colo' identifies a Cloudflare data center, not the user's city.
    else:
        raise ValueError()

    if not re.fullmatch("[A-Z]{2}", country):
        geo = local_record(address, "Country").get("country")
        country = _text(geo.get("iso_code")) if isinstance(geo, dict) else ""
    if not re.fullmatch("[A-Z]{2}", country):
        country = ""
    if not network or type(asn) is not int:
        geo = local_record(address, "ASN")
        organization = _text(geo.get("autonomous_system_organization"))
        network = network or organization
        asn = geo.get("autonomous_system_number")
    if type(asn) is not int or not 1 <= asn <= 4294967295:
        asn = None
    return dict(state="ok", ip=address, country=country, area=area, network=network,
                organization=organization, asn=asn)


def _matches(meta, host, port, source):
    return (meta.get("network") == "tcp" and meta.get("host") == host
            and str(meta.get("destinationPort")) == "443"
            and meta.get("sourceIP") == "127.0.0.1" and str(meta.get("sourcePort")) == str(source)
            and str(meta.get("inboundPort")) == str(port))


def _verify(route, rows, port, source, expected):
    host = TARGETS[route][0]
    matches = [r for r in rows if _matches(r.get("metadata") or {}, host, port, source)]
    if len(matches) != 1:
        return "unverified"
    chain = matches[0].get("chains")
    if not isinstance(chain, list) or not chain:
        return "unverified"
    if route == "domestic":
        valid = chain[0] == "DIRECT" and GPT_GROUP not in chain
    else:
        valid = (chain[0] not in DIRECT and all(item in chain for item in expected)
                 and (GPT_GROUP in chain) == (route == "gpt"))
    return "ok" if valid else "mismatch"


def _observed(rows, source):
    # Inspect only an in-memory snapshot. Never send hostnames or IDs to the UI.
    seen = set()
    for row in rows:
        meta = row.get("metadata") or {}
        host = (meta.get("host") or "").lower().rstrip(".")
        if meta.get("sourceIP") == "127.0.0.1" and str(meta.get("sourcePort")) == str(source):
            continue
        if any(host == d or host.endswith("." + d) for d in ("chatgpt.com", "openai.com")):
            seen.add(GPT_GROUP in (row.get("chains") or []))
    return "other" if False in seen else "matched" if True in seen else "none"


def _probe(reader, route, blocked, port):
    if route == "gpt" and blocked():
        return dict(state="blocked")
    host, path = TARGETS[route]
    conn = None
    try:
        expected = ()
        if route == "gpt":
            selected, _ = reader.selector(require_reject=False)
            if selected in REJECTED:
                return dict(state="blocked")
            if selected in DIRECT:
                return dict(state="mismatch")
            expected = (GPT_GROUP, selected)
        elif route == "primary":
            try:
                _, choices = reader.selector(require_rule=False)
            except Unavailable:
                choices = ()
            expected = reader.primary_selection(choices)

        # Explicit loopback CONNECT ignores environment proxies. Never follow redirects.
        conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=6,
                                           context=ssl.create_default_context())
        conn.set_tunnel(host, 443)
        conn.connect()
        source = conn.sock.getsockname()[1]
        rows = reader.active_connections()
        status = _verify(route, rows, port, source, expected)
        if status != "ok":
            return dict(state=status)
        if route == "gpt":
            if blocked():
                return dict(state="blocked")
            observed = _observed(rows, source)
        del rows
        conn.request("GET", path, headers={"User-Agent": "olk-clash-tools/1.0",
                     "Cache-Control": "no-cache", "Accept-Encoding": "identity", "Connection": "close"})
        with conn.getresponse() as response:
            if response.status != 200:
                return dict(state="failed")
            body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise ValueError()
        result = parse_result(route, body.decode("utf8"))
        if route == "gpt":
            if blocked():
                return dict(state="blocked")
            result["observed"] = observed
        return result
    except Unavailable:
        return dict(state="unverified")
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError,
            TypeError, AttributeError, RecursionError, OverflowError):
        return dict(state="failed")
    finally:
        if conn:
            conn.close()


class ExitChecks:
    """Run fixed destinations outside the sampler lock. Retain no results."""

    def __init__(self):
        self.lock = threading.Lock()
        self.next_check = 0

    def run(self, obj, reader, blocked):
        scope = obj.get("scope")
        if set(obj) != {"scope"} or scope not in (*TARGETS, "all"):
            raise ValueError()
        if not self.lock.acquire(blocking=False):
            raise Unavailable(Message("ip.busy"))
        try:
            if time.monotonic() < self.next_check:
                raise Unavailable(Message("ip.busy"))
            self.next_check = time.monotonic() + 3
            routes = list(TARGETS) if scope == "all" else [scope]
            if scope == "gpt" and blocked():
                return {"gpt": {"state": "blocked"}}
            try:
                probe = reader.probe_reader()
                port = probe.http_port()
            except (OSError, Unavailable, ValueError, http.client.HTTPException) as exc:
                key = getattr(exc.args[0], "key", "") if exc.args else ""
                state = {"error.rule": "rule", "ip.port": "port"}.get(key, "unverified")
                return {r: dict(state="blocked" if r == "gpt" and blocked() else state)
                        for r in routes}
            with ThreadPoolExecutor(max_workers=len(routes), thread_name_prefix="exit-check") as pool:
                tasks = {r: pool.submit(_probe, probe, r, blocked, port) for r in routes}
                return {r: task.result() for r, task in tasks.items()}
        finally:
            self.lock.release()
