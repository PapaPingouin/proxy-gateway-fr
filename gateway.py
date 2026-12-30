"""Proxy HTTP CONNECT pour clients HTTPS. Python 3.11+, sans pip."""

import asyncio
import csv
import gzip
import hashlib
import hmac
import io
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import ssl
import struct
import sys
import tempfile
import time
import urllib.request
from urllib.error import HTTPError
from bisect import bisect_left, bisect_right
from collections import Counter, OrderedDict
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import date, timedelta
from http import HTTPStatus
from heapq import nsmallest
from itertools import islice, zip_longest
from pathlib import Path
from urllib.parse import urlencode, urlsplit

REGION_COUNTRIES = {
    "FR": ("FR",),
    "EU": ("FR", "BE", "NL", "LU", "DE", "CH", "IT", "ES", "GB", "DK", "NO", "MC", "AD"),
}
REGION = os.getenv("GATEWAY_REGION", "FR").strip().upper()
if REGION not in REGION_COUNTRIES:
    raise SystemExit("GATEWAY_REGION doit être FR ou EU")
ALLOWED_COUNTRIES = REGION_COUNTRIES[REGION]
OUTSIDE_REGION = "hors FR" if REGION == "FR" else "hors région"
LISTEN_HOST = os.getenv("GATEWAY_HOST", "0.0.0.0")
LISTEN_PORT = int(os.getenv("GATEWAY_PORT", "8888"))
LISTEN_PORTS = {
    "all": LISTEN_PORT,
    "residential": int(os.getenv("GATEWAY_RESIDENTIAL_PORT", str(max(0, LISTEN_PORT - 1)))),
    "cloud": int(os.getenv("GATEWAY_CLOUD_PORT", str(LISTEN_PORT + 1 if LISTEN_PORT < 65535 else 0))),
}
CACHE_DIR = Path(os.getenv("GATEWAY_CACHE_DIR", str(Path(__file__).resolve().with_name(".gateway-cache"))))
CLASSIFICATION_FILE = Path(os.getenv("GATEWAY_CLASSIFICATION_FILE",
                                    str(Path(__file__).resolve().with_name("classification.json"))))
ADMIN_PREFIX = b"/_gateway/"
ADMIN_TOKEN = os.getenv("GATEWAY_ADMIN_TOKEN", "").encode("utf-8")
MAX_ADMIN_BODY = 4096
MAX_BANS = 1024
MAX_BAN_SECONDS = 7 * 86400
ADMIN_METHODS = {
    b"proxies": b"GET", b"status": b"GET", b"bans": b"GET",
    b"rotate": b"POST", b"use": b"POST", b"ban": b"POST", b"unban": b"POST",
    b"refresh": b"POST",
}
STICKY_TTL = 600
CHECK_INTERVAL = int(os.getenv("GATEWAY_CHECK_INTERVAL", "600"))
STATUS_INTERVAL = 10
CONNECT_TIMEOUT = 4
MAX_CLIENTS = int(os.getenv("GATEWAY_MAX_CLIENTS", "256"))
SOCKET_BUFFER_KIB = int(os.getenv("GATEWAY_SOCKET_BUFFER_KIB", "64"))
STREAM_WRITE_HIGH = 32 * 1024
STREAM_WRITE_LOW = 8 * 1024
METRICS_RESERVED_CLIENTS = 4
TUNNEL_IDLE_TIMEOUT = float(os.getenv("GATEWAY_IDLE_TIMEOUT", "300"))
RELAY_CACHE_TTL = 86400
CONNECT_BUDGET = float(os.getenv("GATEWAY_CONNECT_BUDGET", "3.0"))
STICKY_HEAD_START = 0.75
BACKUP_DELAY = 0.25
RETRY_DELAY = 30
MAX_RECENT_FAILURES = 1024
PROBE_TIMEOUT = 8
FALLBACK_PROBE_TIMEOUT = 6
SOCKS4_VARIANT_TTL = 3600
SOCKS4_VARIANT_LIMIT = 4096
SOCKS4_FIRST_TIMEOUT = 1.5
CLIENT_TIMEOUT = 5
MAX_ATTEMPTS = 4
PROBE_CONCURRENCY = 48
STARTUP_PROBE_CONCURRENCY = 24
SOURCE_CONCURRENCY = 3
FAILED_PROBE_TTL = 600
FOREIGN_PROBE_TTL = 1800
MAX_FAILED_PROBES = 16384
MAX_NEW_PROBES_PER_SCAN = 768
MAX_NEW_PROBES_AFTER_RESTORE = 192
SOURCE_LIMIT = 8 * 1024 * 1024
SOURCE_CHUNK_SIZE = 32 * 1024
MAX_SOURCE_JSON_VALUE = 512 * 1024
TRACE_HOST = "www.cloudflare.com"
FALLBACK_TRACE_HOST = "api64.ipify.org"
SOURCE_PROVIDERS = {
    "proxyscrape": ("ProxyScrape", True, 600),
    "proxifly": ("Proxifly", True, 600),
    "mrmarble": ("MrMarble", True, 600),
    "monosans": ("monosans", True, 600),
    "proxmint": ("Proxmint", True, 600),
    "thespeedx": ("TheSpeedX", True, 600),
    "hproxy": ("HProxy", True, 600),
    "litport": ("Litport", True, 600),
    "proxio": ("Proxio", True, 1200),
    "dahono": ("Dahono", True, 600),
    "hideip": ("HideIP", False, 600),
    "gproxy": ("GProxy", False, 1800),
    "proxyfree": ("Proxy-Free", True, 1800),
    "hproxy48h": ("HProxy 48h", False, 1800),
    "komutan234": ("Komutan234", False, 600),
}


def enabled_sources():
    configured = os.getenv("GATEWAY_SOURCES")
    if configured is None:
        return {key for key, (_, default, _) in SOURCE_PROVIDERS.items() if default}
    selected = {name.strip().lower() for name in configured.split(",") if name.strip()}
    unknown = selected - SOURCE_PROVIDERS.keys()
    if unknown:
        raise SystemExit("Sources inconnues : " + ", ".join(sorted(unknown)))
    return selected


def source_provider(name):
    return name.split()[0].lower()


ENABLED_SOURCES = enabled_sources()
SOURCES = (
    *((f"ProxyScrape {country}", f"https://raw.githubusercontent.com/ProxyScrape/free-proxy-list/main/proxies/countries/{country.lower()}/data.txt") for country in ALLOWED_COUNTRIES),
    *((f"Proxifly {country}", f"https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/{country}/data.txt") for country in ALLOWED_COUNTRIES),
    ("MrMarble", "https://raw.githubusercontent.com/MrMarble/proxy-list/main/all.csv"),
    ("monosans", "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies.json"),
    # Données Proxmint, CC BY 4.0, https://proxmint.com/free-proxies
    ("Proxmint", "https://raw.githubusercontent.com/proxmint/free-proxy-list/main/proxies/all.json"),
    ("HProxy", "https://raw.githubusercontent.com/hproxy-com/free-proxy-list/main/live.json"),
    *((f"Litport {country}", f"https://raw.githubusercontent.com/litportnet/free-proxy-list/live/proxies/countries/{country.lower()}/all.json") for country in ALLOWED_COUNTRIES),
    # Données Proxio, CC BY 4.0, https://proxio.io
    ("Proxio", "https://raw.githubusercontent.com/proxio-io/proxy-list/main/all.json"),
    ("Dahono", "https://raw.githubusercontent.com/Dahono-com/free-proxy-list/main/proxies/proxies.json"),
    ("GProxy", "https://raw.githubusercontent.com/gproxynet/free-proxy-list/main/proxies.json"),
    ("ProxyFree", "https://raw.githubusercontent.com/proxy-free/free-proxy-list/main/proxies.json"),
    ("HProxy48h", "https://raw.githubusercontent.com/hproxy-com/free-proxy-list/main/all.csv"),
    *((f"HideIP {protocol}", f"https://raw.githubusercontent.com/zloi-user/hideip.me/main/{protocol}.txt")
      for protocol in ("http", "https", "socks4", "socks5", "connect")),
)
SOURCES = tuple(feed for feed in SOURCES if source_provider(feed[0]) in ENABLED_SOURCES)
BROAD_SOURCES = tuple(
    (f"{name} {protocol}", f"{base}/{protocol}.txt", protocol)
    for name, base in (
        ("TheSpeedX", "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master"),
        ("Komutan234", "https://raw.githubusercontent.com/komutan234/Proxy-List-Free/main/proxies"),
    )
    if source_provider(name) in ENABLED_SOURCES
    for protocol in ("http", "socks4", "socks5")
)
GEOIP_CSV = os.getenv("GATEWAY_GEOIP_CSV")
PROTOCOLS = {"http", "https", "socks4", "socks5"}
AUTHORITY = re.compile(rb"(\[[0-9A-Fa-f:.]+\]|[0-9A-Za-z._-]{1,253}):([0-9]{1,5})")

# TLS jusqu'au relais public, qui n'a généralement pas de certificat pour son IP.
# La vérification TLS du site cible reste indépendante et obligatoire pour les sondes.
RELAY_TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
RELAY_TLS.check_hostname = False
RELAY_TLS.verify_mode = ssl.CERT_NONE


@dataclass(frozen=True, slots=True)
class Relay:
    protocol: str
    host: str
    port: int

    def __str__(self):
        return f"{self.protocol}://{authority(self.host, self.port)}"


@dataclass(frozen=True)
class Tunnel:
    relay: Relay
    ip: str
    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    duration: float


class Console:
    def __init__(self):
        self.tty = sys.stdout.isatty()
        self.status_visible = False

    def log(self, message):
        prefix = "\r\x1b[2K" if self.status_visible else ""
        print(f"{prefix}{time.strftime('%H:%M:%S')} {message}", flush=True)
        self.status_visible = False

    def status(self, message):
        if self.tty:
            width = max(1, shutil.get_terminal_size().columns - 1)
            line = f"{time.strftime('%H:%M:%S')} {message}"[:width]
            print(f"\r\x1b[2K{line}", end="", flush=True)
            self.status_visible = True
        else:
            self.log(message)

    def finish(self):
        if self.status_visible:
            print(flush=True)
            self.status_visible = False


class DurationHistogram:
    bounds = (0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 3, 5, 10)

    def __init__(self):
        self.buckets = [0] * (len(self.bounds) + 1)
        self.total = 0.0

    def observe(self, seconds):
        self.buckets[bisect_left(self.bounds, seconds)] += 1
        self.total += seconds

    def samples(self, name, label=""):
        labels = f"{label}," if label else ""
        count = 0
        for bound, frequency in zip((*self.bounds, "+Inf"), self.buckets):
            count += frequency
            yield f'{name}_bucket{{{labels}le="{bound}"}} {count}'
        suffix = "{" + label + "}" if label else ""
        yield f"{name}_sum{suffix} {self.total}"
        yield f"{name}_count{suffix} {count}"


def open_url(url):
    # Évite de renvoyer les téléchargements vers la passerelle via HTTP_PROXY.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, headers={"User-Agent": "gateway.py"})
    return opener.open(request, timeout=8)


COUNTRY_NAMES = {
    "france": "FR", "belgium": "BE", "netherlands": "NL", "the netherlands": "NL",
    "luxembourg": "LU", "germany": "DE", "switzerland": "CH", "italy": "IT",
    "spain": "ES", "united kingdom": "GB", "great britain": "GB", "uk": "GB",
    "denmark": "DK", "norway": "NO", "monaco": "MC", "andorra": "AD",
}


def country_code(value):
    value = str(value or "").strip()
    return COUNTRY_NAMES.get(value.casefold(), value.upper())


class RegionalRanges:
    # Les adresses réseau sont en ordre big-endian, y compris les IPv6.
    formats = {4: struct.Struct("!4s4s2s"), 6: struct.Struct("!16s16s2s")}

    def __init__(self, rows):
        buffers = {4: bytearray(), 6: bytearray()}
        last = {4: b"", 6: b""}
        ordered = {4: True, 6: True}
        countries = {country: country.encode("ascii") for country in ALLOWED_COUNTRIES}
        for row in rows:
            if len(row) != 3 or row[2] not in countries:
                continue
            version = 6 if ":" in row[0] else 4
            family = socket.AF_INET6 if version == 6 else socket.AF_INET
            try:
                start, end = socket.inet_pton(family, row[0]), socket.inet_pton(family, row[1])
            except OSError as error:
                raise ValueError("Plage d'adresses invalide") from error
            if start > end:
                raise ValueError("Plage d'adresses invalide")
            record = start + end + countries[row[2]]
            ordered[version] = ordered[version] and record >= last[version]
            last[version] = record
            buffers[version].extend(record)

        self.ranges = {}
        for version, layout in self.formats.items():
            raw = buffers.pop(version)
            entries = layout.iter_unpack(raw)
            if not ordered[version]:
                # Les CSV locaux peuvent présenter les plages dans un autre ordre.
                entries = sorted(entries)
            merged = bytearray()
            previous = None
            for start, end, country in entries:
                if previous is not None:
                    old_start, old_end, old_country = previous
                    if country == old_country and int.from_bytes(start, "big") <= int.from_bytes(old_end, "big") + 1:
                        previous = old_start, max(old_end, end), country
                        continue
                    merged.extend(layout.pack(*previous))
                previous = start, end, country
            if previous is not None:
                merged.extend(layout.pack(*previous))
            self.ranges[version] = merged
        self.set_size()

    def set_size(self):
        self.size_bytes = sum(map(len, self.ranges.values()))
        self.count = sum(len(self.ranges[v]) // layout.size for v, layout in self.formats.items())
        if not self.count:
            raise ValueError("Aucune plage de la région dans la base")

    def country(self, address):
        records = self.ranges[address.version]
        layout = self.formats[address.version]
        packed = address.packed
        width = len(packed)
        low, high = 0, len(records) // layout.size
        while low < high:
            middle = (low + high) // 2
            offset = middle * layout.size
            if records[offset:offset + width] <= packed:
                low = middle + 1
            else:
                high = middle
        if low:
            _, end, country = layout.unpack_from(records, (low - 1) * layout.size)
            if packed <= end:
                return country.decode("ascii")
        return None

    def __contains__(self, address):
        return self.country(address) is not None


GEOIP_CACHE_TTL = 7 * 86400
GEOIP_CACHE_MAX_BYTES = 64 * 1024 * 1024
GEOIP_CACHE_VERSION = "PGEO1"


def read_geoip_cache(path):
    with path.open("rb") as stream:
        metadata = os.fstat(stream.fileno())
        fresh_until = metadata.st_mtime + GEOIP_CACHE_TTL
        if fresh_until <= time.time() or metadata.st_size > GEOIP_CACHE_MAX_BYTES:
            raise ValueError("Cache GeoIP expiré ou trop volumineux")
        version, profile, release, size_v4 = stream.readline(128).decode("ascii").split()
        if (version != GEOIP_CACHE_VERSION or profile != ",".join(ALLOWED_COUNTRIES)
                or re.fullmatch(r"[0-9]{4}-[0-9]{2}", release) is None):
            raise ValueError("Cache GeoIP incompatible")
        size_v4 = int(size_v4)
        size_v6 = metadata.st_size - stream.tell() - size_v4
        if (size_v4 < 0 or size_v6 < 0 or size_v4 % RegionalRanges.formats[4].size
                or size_v6 % RegionalRanges.formats[6].size):
            raise ValueError("Taille du cache GeoIP invalide")
        index = RegionalRanges.__new__(RegionalRanges)
        index.ranges = {4: stream.read(size_v4), 6: stream.read(size_v6)}
    if len(index.ranges[4]) != size_v4 or len(index.ranges[6]) != size_v6:
        raise ValueError("Cache GeoIP tronqué")
    index.set_size()
    index.cache_fresh_until = fresh_until
    return index, release


def write_geoip_cache(path, index, release):
    if index.size_bytes >= GEOIP_CACHE_MAX_BYTES:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem + "-",
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            profile = ",".join(ALLOWED_COUNTRIES)
            stream.write(f"{GEOIP_CACHE_VERSION} {profile} {release} {len(index.ranges[4])}\n".encode("ascii"))
            stream.write(index.ranges[4])
            stream.write(index.ranges[6])
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_geoip():
    if GEOIP_CSV:
        opener = gzip.open if GEOIP_CSV.endswith(".gz") else open
        with opener(GEOIP_CSV, "rt", encoding="utf-8-sig", newline="") as stream:
            return RegionalRanges(csv.reader(stream)), None

    path = CACHE_DIR / f"geoip-{REGION}.bin"
    try:
        return read_geoip_cache(path)
    except (OSError, ValueError):
        pass

    # IP Geolocation by DB-IP, https://db-ip.com, CC BY 4.0.
    month = date.today().replace(day=1)
    last_month = month - timedelta(days=1)
    for release in (month.strftime("%Y-%m"), last_month.strftime("%Y-%m")):
        url = f"https://download.db-ip.com/free/dbip-country-lite-{release}.csv.gz"
        try:
            with open_url(url) as response, gzip.GzipFile(fileobj=response) as compressed:
                with io.TextIOWrapper(compressed, encoding="utf-8", newline="") as stream:
                    index = RegionalRanges(csv.reader(stream))
            try:
                write_geoip_cache(path, index, release)
            except OSError:
                pass  # L’index en mémoire est utilisable avec un cache en lecture seule.
            return index, release
        except (OSError, EOFError, ValueError, csv.Error) as error:
            last_error = error
    raise last_error


def public_ip(value):
    address = ipaddress.ip_address(value)
    if not address.is_global or address.is_multicast or getattr(address, "scope_id", None):
        raise ValueError("Adresse IP non publique")
    return str(address)


class BoundedSource(io.RawIOBase):
    def __init__(self, response):
        super().__init__()
        self.response = response
        self.remaining = SOURCE_LIMIT

    def readable(self):
        return True

    def readinto(self, buffer):
        chunk = self.response.read(min(len(buffer), self.remaining + 1))
        if len(chunk) > self.remaining:
            raise ValueError("Liste trop volumineuse")
        buffer[:len(chunk)] = chunk
        self.remaining -= len(chunk)
        return len(chunk)


class SourceJSON:
    """Décode une valeur à la fois, avec un tampon indépendant de la taille du flux."""

    whitespace = re.compile(r"[ \t\r\n]*")

    def __init__(self, stream):
        self.stream = stream
        self.decoder = json.JSONDecoder()
        self.buffer = ""
        self.position = 0

    def peek(self):
        while True:
            self.position = self.whitespace.match(self.buffer, self.position).end()
            if self.position < len(self.buffer):
                return self.buffer[self.position]
            self.buffer = self.stream.read(SOURCE_CHUNK_SIZE)
            self.position = 0
            if not self.buffer:
                return ""

    def expect(self, token):
        if self.peek() != token:
            raise ValueError(f"Flux JSON invalide, caractère {token!r} attendu")
        self.position += 1

    def value(self, delimiters):
        if not self.peek():
            raise ValueError("Flux JSON tronqué")
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.position)
            except json.JSONDecodeError:
                pass  # Une valeur peut chevaucher deux blocs.
            except RecursionError as error:
                raise ValueError("Valeur JSON trop imbriquée") from error
            else:
                separator = self.whitespace.match(self.buffer, end).end()
                if separator < len(self.buffer) and self.buffer[separator] in delimiters:
                    if end - self.position > MAX_SOURCE_JSON_VALUE:
                        raise ValueError("Valeur JSON trop volumineuse")
                    self.position = end
                    return value
                # Au bord du bloc, un nombre peut encore avoir des chiffres
                # ou un exposant. Attends son séparateur avant de le valider.
            self.buffer = self.buffer[self.position:]
            self.position = 0
            if len(self.buffer) > MAX_SOURCE_JSON_VALUE:
                raise ValueError("Valeur JSON invalide ou trop volumineuse")
            chunk = self.stream.read(SOURCE_CHUNK_SIZE)
            if not chunk:
                raise ValueError("Flux JSON invalide ou tronqué")
            self.buffer += chunk

    def array(self):
        self.expect("[")
        if self.peek() != "]":
            while True:
                yield self.value(",]")
                if self.peek() != ",":
                    break
                self.expect(",")
        self.expect("]")

    def rows(self, wrapped):
        if wrapped and self.peek() == "{":
            self.expect("{")
            found = False
            if self.peek() != "}":
                while True:
                    key = self.value(":")
                    if not isinstance(key, str):
                        raise ValueError("Clé JSON invalide")
                    self.expect(":")
                    if key == "proxies":
                        if found:
                            raise ValueError("Tableau proxies dupliqué")
                        yield from self.array()
                        found = True
                    else:
                        self.value(",}")
                    if self.peek() != ",":
                        break
                    self.expect(",")
            self.expect("}")
            if not found:
                raise ValueError("Tableau proxies manquant")
        else:
            yield from self.array()
        if self.peek():
            raise ValueError("Données après la fin du flux JSON")


def source_entries(name, stream):
    if source_provider(name) in {"proxyscrape", "proxifly", "litport"}:
        name = name.split()[0]
    if name.startswith("HideIP "):
        protocol = name.split()[1]
        for line in stream:
            endpoint, separator, country = line.strip().rpartition(":")
            if separator and country_code(country) in ALLOWED_COUNTRIES:
                match = AUTHORITY.fullmatch(endpoint.encode("ascii", errors="replace"))
                if match:
                    yield ("http" if protocol == "connect" else protocol,
                           match[1].decode().strip("[]"), match[2].decode())
    elif name in {"ProxyScrape", "Proxifly"}:
        for line in stream:
            try:
                endpoint = urlsplit(line.strip())
                if endpoint.username is not None or endpoint.path or endpoint.query or endpoint.fragment:
                    continue
                yield endpoint.scheme, endpoint.hostname, endpoint.port
            except ValueError:
                continue
    elif name == "MrMarble":
        rows = csv.DictReader(stream)
        if not {"scheme", "ip", "port", "country"}.issubset(rows.fieldnames or ()):
            raise ValueError("En-tête CSV inattendu")
        for row in rows:
            if country_code(row["country"]) in ALLOWED_COUNTRIES:
                yield row["scheme"], row["ip"], row["port"]
    elif name == "HProxy48h":
        rows = csv.DictReader(stream)
        if not {"ip", "port", "protocols", "country"}.issubset(rows.fieldnames or ()):
            raise ValueError("En-tête CSV HProxy inattendu")
        for row in rows:
            if country_code(row["country"]) in ALLOWED_COUNTRIES:
                for protocol in (row["protocols"] or "").lower().split("|"):
                    if protocol == "https":
                        yield "http", row["ip"], row["port"]
                    yield protocol, row["ip"], row["port"]
    else:
        for row in SourceJSON(stream).rows(wrapped=name in {"Proxio", "ProxyFree"}):
            if not isinstance(row, dict):
                continue
            if name == "monosans":
                geo = row.get("geolocation")
                country = geo.get("country") if isinstance(geo, dict) else None
                if (isinstance(country, dict) and country_code(country.get("iso_code")) in ALLOWED_COUNTRIES
                        and not row.get("username") and not row.get("password")):
                    yield row.get("protocol"), row.get("host"), row.get("port")
            elif name == "ProxyFree":
                if country_code(row.get("country_code")) in ALLOWED_COUNTRIES and isinstance(row.get("protocol"), str):
                    protocol = row["protocol"].lower()
                    yield ("http" if protocol == "https" else protocol), row.get("ip"), row.get("port")
            elif name in {"HProxy", "Proxio", "Dahono", "GProxy"}:
                country = country_code(row.get("code") or row.get("country"))
                if country not in ALLOWED_COUNTRIES:
                    continue
                host, port = row.get("ip"), row.get("port")
                if host is None:
                    endpoint = row.get("proxy")
                    if not isinstance(endpoint, str):
                        continue
                    match = AUTHORITY.fullmatch(endpoint.encode("ascii", errors="replace"))
                    if not match:
                        continue
                    host, port = match[1].decode().strip("[]"), match[2].decode()
                protocols = row.get("protocols", [row.get("protocol")])
                if not isinstance(protocols, list):
                    continue
                for protocol in protocols:
                    if not isinstance(protocol, str):
                        continue
                    protocol = protocol.lower()
                    if protocol.startswith("connect"):
                        yield "http", host, port
                    elif protocol == "https":
                        # Ces flux peuvent désigner CONNECT ou TLS jusqu'au relais.
                        # Les deux variantes restent soumises à nos tests HTTPS.
                        yield "http", host, port
                        yield "https", host, port
                    else:
                        yield protocol, host, port
            elif country_code(row.get("country")) in ALLOWED_COUNTRIES:
                yield row.get("protocol"), row.get("ip"), row.get("port")


def fetch_source(name, url):
    candidates = {}
    try:
        with (open_url(url) as response,
              io.TextIOWrapper(io.BufferedReader(BoundedSource(response)),
                               encoding="utf-8-sig", newline="") as stream):
            for protocol, host, port in source_entries(name, stream):
                if not isinstance(protocol, str) or protocol not in PROTOCOLS:
                    continue
                if type(port) not in (int, str):
                    continue
                try:
                    number = int(port)
                    if not 1 <= number <= 65535:
                        continue
                    relay = Relay(protocol, public_ip(host), number)
                except ValueError:
                    continue
                candidates[relay] = None
    except HTTPError as error:
        if source_provider(name) in {"litport", "proxyscrape", "proxifly"} and error.code == 404:
            return []
        raise
    return list(candidates)


def fetch_broad_source(url, protocol, ranges):
    candidates = {}
    size = 0
    with open_url(url) as response:
        for line in iter(lambda: response.readline(1024), b""):
            size += len(line)
            if size > SOURCE_LIMIT:
                break
            target = AUTHORITY.fullmatch(line.strip())
            if target is None:
                continue
            port = int(target[2])
            if not 1 <= port <= 65535:
                continue
            try:
                host = public_ip(target[1].decode("ascii").strip("[]"))
            except ValueError:
                continue
            if ipaddress.ip_address(host) in ranges:
                candidates[Relay(protocol, host, port)] = None
    return list(candidates)


def authority(host, port):
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def parse_admin_relay(value):
    if not isinstance(value, str) or not value.isascii() or any(char.isspace() for char in value):
        raise ValueError("relay doit être une URL de relais, par exemple socks5://51.15.1.1:1080")
    endpoint = urlsplit(value)
    if (endpoint.scheme not in PROTOCOLS or endpoint.username is not None
            or endpoint.path or endpoint.query or endpoint.fragment or not endpoint.port):
        raise ValueError("URL de relais invalide")
    return Relay(endpoint.scheme, public_ip(endpoint.hostname), endpoint.port)


def http_status(headers):
    version, status, *_ = headers.split(b"\r\n", 1)[0].split()
    if version not in (b"HTTP/1.0", b"HTTP/1.1") or len(status) != 3 or not status.isdigit():
        raise ValueError("Réponse HTTP invalide")
    return int(status)


class ProxyConnectRefused(OSError):
    """Le relais répond, mais refuse la destination demandée."""


socks4_variants = OrderedDict()


def configure_tcp_buffers(connection):
    if SOCKET_BUFFER_KIB:
        size = SOCKET_BUFFER_KIB * 1024
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, size)
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, size)


async def open_relay_connection(relay, *, tls=False):
    # Les adresses de relais sont numériques (IPv4 ou IPv6).
    family = socket.AF_INET6 if ":" in relay.host else socket.AF_INET
    connection = socket.socket(family, socket.SOCK_STREAM)
    try:
        # Fixe le tampon avant le handshake TCP, donc avant le window scaling.
        configure_tcp_buffers(connection)
        connection.setblocking(False)
        await asyncio.get_running_loop().sock_connect(connection, (relay.host, relay.port))
        if tls:
            reader, writer = await asyncio.open_connection(
                sock=connection, ssl=RELAY_TLS, server_hostname=relay.host, ssl_shutdown_timeout=2,
            )
        else:
            reader, writer = await asyncio.open_connection(sock=connection)
    except BaseException:
        connection.close()
        raise
    writer.transport.set_write_buffer_limits(high=STREAM_WRITE_HIGH, low=STREAM_WRITE_LOW)
    return reader, writer


async def socks4_tunnel(relay, host, port):
    async def attempt(use_socks4a):
        writer = None
        connected = False
        try:
            if literal is not None:
                address, suffix = literal.packed, b""
            elif use_socks4a:
                address, suffix = b"\x00\x00\x00\x01", host.encode("ascii") + b"\x00"
            else:
                # SOCKS4 classique attend une IPv4 ; le TLS client garde son nom d'origine.
                results = await asyncio.get_running_loop().getaddrinfo(
                    host, None, family=socket.AF_INET, type=socket.SOCK_STREAM
                )
                if not results:
                    raise OSError("Aucune IPv4 pour la destination SOCKS4")
                address = ipaddress.IPv4Address(results[0][4][0]).packed
                suffix = b""
            reader, writer = await open_relay_connection(relay)
            writer.write(b"\x04\x01" + struct.pack("!H", port) + address + b"\x00" + suffix)
            await writer.drain()
            if (await reader.readexactly(8))[:2] != b"\x00\x5a":
                raise ProxyConnectRefused("SOCKS4/4a CONNECT refusé")
            connected = True
            return reader, writer
        finally:
            if writer is not None and not connected:
                writer.transport.abort()

    try:
        literal = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        if ":" in host:
            raise OSError("SOCKS4 ne prend pas en charge les destinations IPv6")
        literal = None

    async with asyncio.timeout(CONNECT_TIMEOUT):
        if literal is not None:
            return await attempt(False)
        cached = socks4_variants.get(relay)
        known = bool(cached and cached[1] > time.monotonic())
        first = cached[0] if known else True
        try:
            async with asyncio.timeout(2.5 if known else SOCKS4_FIRST_TIMEOUT):
                streams = await attempt(first)
            variant = first
        except (ProxyConnectRefused, asyncio.IncompleteReadError, ConnectionResetError,
                BrokenPipeError, socket.gaierror, TimeoutError):
            streams = await attempt(not first)
            variant = not first
        socks4_variants[relay] = (variant, time.monotonic() + SOCKS4_VARIANT_TTL)
        socks4_variants.move_to_end(relay)
        if len(socks4_variants) > SOCKS4_VARIANT_LIMIT:
            socks4_variants.popitem(last=False)
        return streams


async def open_tunnel_via_proxy(relay, host, port):
    if relay.protocol == "socks4":
        return await socks4_tunnel(relay, host, port)
    writer = None
    connected = False
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            reader, writer = await open_relay_connection(relay, tls=relay.protocol == "https")
            if relay.protocol in {"http", "https"}:
                target = authority(host, port)
                writer.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode("ascii"))
                await writer.drain()
                headers = await reader.readuntil(b"\r\n\r\n")
                if not 200 <= http_status(headers) < 300:
                    raise ProxyConnectRefused("HTTP CONNECT refusé")
            elif relay.protocol == "socks5":
                writer.write(b"\x05\x01\x00")
                await writer.drain()
                if await reader.readexactly(2) != b"\x05\x00":
                    raise OSError("SOCKS5 sans authentification indisponible")
                try:
                    address = ipaddress.ip_address(host)
                except ValueError:
                    name = host.encode("ascii")
                    destination = b"\x03" + bytes([len(name)]) + name
                else:
                    destination = (b"\x01" if address.version == 4 else b"\x04") + address.packed
                writer.write(b"\x05\x01\x00" + destination + struct.pack("!H", port))
                await writer.drain()
                reply = await reader.readexactly(4)
                if reply[:3] != b"\x05\x00\x00":
                    raise ProxyConnectRefused("SOCKS5 CONNECT refusé")
                length = {1: 4, 4: 16}.get(reply[3])
                if reply[3] == 3:
                    length = (await reader.readexactly(1))[0]
                if length is None:
                    raise OSError("Adresse SOCKS5 invalide")
                await reader.readexactly(length + 2)
        connected = True
        return reader, writer
    finally:
        if writer is not None and not connected:
            writer.transport.abort()


async def probe_body(reader, headers):
    fields = {}
    for line in headers.split(b"\r\n")[1:]:
        name, separator, value = line.partition(b":")
        if separator:
            fields[name.lower()] = value.strip().lower()
    if fields.get(b"transfer-encoding") == b"chunked":
        body = bytearray()
        while True:
            size = int((await reader.readline()).split(b";", 1)[0].strip(), 16)
            if size < 0 or len(body) + size > 4096:
                raise ValueError("Réponse trop longue")
            if size == 0:
                return bytes(body)
            body.extend(await reader.readexactly(size))
            if await reader.readexactly(2) != b"\r\n":
                raise ValueError("Chunk HTTP invalide")
    if b"content-length" in fields:
        length = int(fields[b"content-length"])
        if not 0 <= length <= 4096:
            raise ValueError("Réponse trop longue")
        return await reader.readexactly(length)
    body = bytearray()
    while chunk := await reader.read(1024):
        body.extend(chunk)
        if len(body) > 4096:
            raise ValueError("Réponse trop longue")
    return bytes(body)


async def probe_endpoint(relay, tls_context, host, path, timeout, geoip=None):
    writer = None
    started = time.monotonic()
    try:
        async with asyncio.timeout(timeout):
            reader, writer = await open_tunnel_via_proxy(relay, host, 443)
            connect_duration = time.monotonic() - started
            await writer.start_tls(tls_context, server_hostname=host)
            writer.write(
                f"GET {path} HTTP/1.0\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode("ascii")
            )
            await writer.drain()
            headers = await reader.readuntil(b"\r\n\r\n")
            status = http_status(headers)
            if status != 200:
                return None, f"HTTP {status}", None, True, None
            body = await probe_body(reader, headers)
            if geoip is not None:
                response = json.loads(body)
                if not isinstance(response, dict) or not isinstance(response.get("ip"), str):
                    raise ValueError("Réponse ipify invalide")
                ip = public_ip(response["ip"])
                country = geoip.country(ipaddress.ip_address(ip))
                if country in ALLOWED_COUNTRIES:
                    return ip, "OK", connect_duration, False, country
                return None, "pays non confirmé", None, False, None
            fields = dict(line.split(b"=", 1) for line in body.splitlines() if b"=" in line)
            country = country_code(fields.get(b"loc", b"").decode("ascii"))
            if country in ALLOWED_COUNTRIES:
                return public_ip(fields.get(b"ip", b"").decode("ascii")), "OK", connect_duration, False, country
            if re.fullmatch(r"[A-Z]{2}", country) and country != "XX":
                return None, OUTSIDE_REGION, None, False, None
            return None, "pays absent", None, True, None
    except ProxyConnectRefused:
        return None, "échec connexion", None, True, None
    except TimeoutError:
        return None, "délai dépassé", None, writer is not None, None
    except ssl.SSLError:
        return None, "échec TLS", None, writer is not None, None
    except OSError:
        return None, "échec connexion", None, writer is not None, None
    except (TypeError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        return None, "réponse invalide", None, writer is not None, None
    finally:
        if writer is not None:
            # La sonde a fini de lire la réponse. Libère les tampons TLS même
            # si le relais ne termine pas le dialogue de fermeture.
            writer.transport.abort()


async def probe_relay(relay, tls_context, geoip=None, fallback_counts=None):
    primary = await probe_endpoint(relay, tls_context, TRACE_HOST, "/cdn-cgi/trace", PROBE_TIMEOUT)
    ip, outcome, duration, retry, country = primary
    if ip or not retry or geoip is None:
        return ip, outcome, duration, country
    ip, outcome, duration, _, country = await probe_endpoint(
        relay, tls_context, FALLBACK_TRACE_HOST, "/?format=json", FALLBACK_PROBE_TIMEOUT, geoip
    )
    if fallback_counts is not None:
        fallback_counts["ok" if ip else "unconfirmed" if outcome == "pays non confirmé" else "failed"] += 1
    return ip, outcome, duration, country


# Classification indicative : les ASN d'accès exigent également un PTR d'abonné.
DEFAULT_CLASSIFICATION = {
    "cloud_asns": [16276, 12876, 16509, 14618, 8075, 396982,
                   24940, 14061, 51167, 20473],
    "access_ptr": {
        "3215": [r"\.abo\.wanadoo\.fr$"],
        "12322": [r"\.subs\.proxad\.net$"],
        "15557": [r"\.rev\.sfr\.net$"],
        "21502": [r"\.rev\.numericable\.fr$"],
        "5410": [r"\.abo\.bbox\.fr$"],
    },
    "cloud_ptr": [r"\.(?:ovh\.net|scaleway\.com|online\.net|amazonaws\.com|"
                  r"googleusercontent\.com|cloudapp\.azure\.com|your-server\.de|"
                  r"digitalocean\.com|vultr\.com|contaboserver\.net)$"],
}
# Règles complémentaires prudentes : ASN et PTR d'accès doivent correspondre.
EU_ACCESS_PTR = {
    "2856": [r"^host[0-9-]+\.range[0-9-]+\.btcentralplus\.com$"],
    "5089": [r"^cpc[0-9]+-[a-z0-9-]+-cust[0-9]+\.[0-9-]+\.cable\.virginm\.net$"],
    "3320": [r"^p[0-9a-f]+\.dip0\.t-ipconnect\.de$"],
    "3352": [r"^[0-9]+\.red-[0-9-]+\.dynamicip\.rima-tde\.net$"],
}
# ASN d'opérateurs d'accès à confirmer sur l'IP de sortie, jamais sur le relais.
# Les réseaux mixtes peuvent héberger des entreprises : l'inférence reste indicative.
EXTRA_ACCESS_ASNS = {
    "51207",  # Free Mobile
    "5432", "6848",  # Proximus, Telenet
    "1136",  # KPN
    "3209", "3269", "5607", "3303",  # Vodafone DE, TIM, Sky, Swisscom
    "2119", "3292", "6661", "6758", "6752",  # Telenor, TDC, POST, Monaco, Andorra
}
ACCESS_HINT = re.compile(
    r"(?:^|[.\-_])(?:abo|subs|dyn(?:amic)?(?:ip)?|a?dsl|vdsl|pool|cust(?:omer)?|"
    r"broadband|cable|ftth|fttp|ppp|mobile|access|residential)(?:[.\-_0-9]|$)", re.I
)
NON_ACCESS_HINT = re.compile(
    r"(?:^|[.\-_])(?:vps|servers?|hosting|cloud|compute|dedicated|colo|business|"
    r"enterprise|corp|routers?|gateway|gw|core|backbone|dns|mail|static)(?:[.\-_0-9]|$)", re.I
)
RESIDENTIAL_POLICY = os.getenv("GATEWAY_RESIDENTIAL_POLICY", "isp").strip().lower()
if RESIDENTIAL_POLICY not in ("strict", "isp"):
    raise SystemExit("GATEWAY_RESIDENTIAL_POLICY doit être strict ou isp")
CLASSIFICATION_EVIDENCE = ("asn_ptr", "asn_access", "cloud_asn", "cloud_ptr",
                           "pending", "asn_unavailable", "ptr_missing", "unmatched")
CACHE_TTL = 7 * 86400
UNKNOWN_TTL = 3600
CACHE_MAX = 5000
RIPE_DAILY_LIMIT = 900


class CsvCache:
    def __init__(self, path, columns, log, signature=None, legacy_signature=None, changed_asns=()):
        self.path = path
        self.columns = columns
        self.log = log
        self.signature = signature
        self.legacy_signature = legacy_signature
        self.changed_asns = set(changed_asns)
        self.entries = OrderedDict()
        try:
            with path.open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    try:
                        self.remember(row)
                    except (TypeError, ValueError, KeyError):
                        continue
        except FileNotFoundError:
            pass
        except (OSError, csv.Error, UnicodeError) as error:
            log(f"[CLASSIFICATION] Lecture {path.name}: {error}")

    def remember(self, row):
        row = {name: row[name] for name in self.columns}
        if self.signature is not None and row["rules"] != self.signature:
            # Seules les anciennes règles exactement identiques hors ajout ASN
            # sont migrables ; les modifications de configuration restent invalidantes.
            if row["rules"] != self.legacy_signature or row["asn"] in self.changed_asns:
                return
            row["rules"] = self.signature
        key = row[self.columns[0]]
        if self.columns[0] == "ip":
            key = str(ipaddress.ip_address(key))
            if row["type"] not in ("residential", "cloud", "unknown"):
                raise ValueError("classification invalide")
        else:
            key = str(ipaddress.ip_network(key))
        expires = float(row["expires"])
        if not math.isfinite(expires):
            raise ValueError("expiration invalide")
        self.entries.pop(key, None)
        if expires > time.time():
            self.entries[key] = row
            if len(self.entries) > CACHE_MAX:
                self.entries.popitem(last=False)

    def get(self, key):
        row = self.entries.get(key)
        if row and float(row["expires"]) > time.time():
            return row
        return None

    def put(self, row):
        self.remember(row)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            empty = not self.path.exists() or self.path.stat().st_size == 0
            with self.path.open("a", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=self.columns)
                if empty:
                    writer.writeheader()
                writer.writerow(row)
        except OSError as error:
            self.log(f"[CLASSIFICATION] Écriture {self.path.name}: {error}")

    def compact(self):
        now = time.time()
        self.entries = OrderedDict((key, row) for key, row in self.entries.items()
                                   if float(row["expires"]) > now)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=self.columns)
                writer.writeheader()
                writer.writerows(self.entries.values())
            temporary.replace(self.path)
        except OSError as error:
            self.log(f"[CLASSIFICATION] Purge {self.path.name}: {error}")


def fetch_ripe(endpoint, resource):
    query = urlencode({"resource": resource})
    with open_url(f"https://stat.ripe.net/data/{endpoint}/data.json?{query}") as response:
        result = json.loads(response.read(256 * 1024))
    if not isinstance(result, dict) or result.get("status") != "ok" or not isinstance(result.get("data"), dict):
        raise ValueError("Réponse RIPEstat invalide")
    return result["data"]


def reverse_dns(ip):
    try:
        name = socket.gethostbyaddr(ip)[0].lower().rstrip(".")
        return name
    except OSError:
        return ""


def forward_confirms(name, ip):
    try:
        return any(ipaddress.ip_address(item[4][0]) == ipaddress.ip_address(ip)
                   for item in socket.getaddrinfo(name, None))
    except (OSError, ValueError):
        return False


class Classifier:
    def __init__(self, log):
        self.log = log
        self.rules = DEFAULT_CLASSIFICATION
        if CLASSIFICATION_FILE.is_file():
            with CLASSIFICATION_FILE.open(encoding="utf-8") as stream:
                self.rules = json.load(stream)
        # La politique ISP est appliquée aux observations ASN/PTR en cache,
        # sans modifier leur signature de classification stricte.
        access_override = self.rules.get("access_asns")
        self.rules = {key: value for key, value in self.rules.items() if key != "access_asns"}
        # Classification indépendante de la région : c'est la même IP de sortie.
        legacy_signature = hashlib.sha256(json.dumps(self.rules, sort_keys=True).encode()).hexdigest()[:16]
        changed_asns = EU_ACCESS_PTR.keys() - self.rules["access_ptr"].keys()
        self.rules = {**self.rules, "access_ptr": {**EU_ACCESS_PTR, **self.rules["access_ptr"]}}
        self.cloud_asns = {str(asn) for asn in self.rules["cloud_asns"]}
        self.access_ptr = {str(asn): [re.compile(pattern, re.I) for pattern in patterns]
                           for asn, patterns in self.rules["access_ptr"].items()}
        self.cloud_ptr = [re.compile(pattern, re.I) for pattern in self.rules["cloud_ptr"]]
        self.access_asns = ({str(asn) for asn in access_override} if access_override is not None else
                            (EXTRA_ACCESS_ASNS | self.access_ptr.keys()) -
                            {asn for asn, patterns in self.access_ptr.items() if not patterns})
        self.signature = hashlib.sha256(json.dumps(self.rules, sort_keys=True).encode()).hexdigest()[:16]
        self.ips = CsvCache(CACHE_DIR / "ip-cache.csv",
                            ("ip", "asn", "operator", "ptr", "type", "expires", "rules"),
                            log, self.signature, legacy_signature, changed_asns)
        self.asns = CsvCache(CACHE_DIR / "asn-cache.csv",
                             ("prefix", "asn", "operator", "expires"), log)
        self.day = None
        self.api_calls = 0
        self.totals = Counter()

    def inferred_access(self, row):
        asn, ptr = row["asn"], row["ptr"]
        return (RESIDENTIAL_POLICY == "isp" and asn in self.access_asns and asn not in self.cloud_asns
                and not NON_ACCESS_HINT.search(ptr) and not any(pattern.search(ptr) for pattern in self.cloud_ptr)
                and (not ptr or ACCESS_HINT.search(ptr) is not None))

    def info(self, ip):
        row = self.ips.get(ip)
        if row is None:
            return {}
        if row["type"] == "unknown" and self.inferred_access(row):
            return {**row, "type": "residential"}
        return row

    def kind(self, ip):
        return self.info(ip).get("type", "unknown")

    def evidence(self, ip):
        row = self.ips.get(ip)
        if row is None:
            return "pending"
        if row["type"] == "residential":
            return "asn_ptr"
        if row["type"] == "cloud":
            return "cloud_asn" if row["asn"] in self.cloud_asns else "cloud_ptr"
        if self.inferred_access(row):
            return "asn_access"
        if not row["asn"]:
            return "asn_unavailable"
        return "ptr_missing" if not row["ptr"] else "unmatched"

    def prefix_info(self, ip):
        address = ipaddress.ip_address(ip)
        # Recherche du préfixe le plus spécifique, sans scanner les plages.
        for length in range(address.max_prefixlen, -1, -1):
            network = ipaddress.ip_network((address, length), strict=False)
            row = self.asns.get(str(network))
            if row:
                return row
        return None

    async def ripe(self, endpoint, resource):
        today = date.today()
        if today != self.day:
            self.day = today
            self.api_calls = 0
        if self.api_calls >= RIPE_DAILY_LIMIT:
            raise OSError("Quota quotidien RIPEstat atteint")
        self.api_calls += 1
        return await asyncio.to_thread(fetch_ripe, endpoint, resource)

    async def resolve(self, ip):
        if self.ips.get(ip):
            return
        asn = operator = ptr = ""
        kind = "unknown"
        try:
            row = self.prefix_info(ip)
            if row is None:
                info = await self.ripe("network-info", ip)
                origins = {str(value) for value in info.get("asns", [])}
                network = ipaddress.ip_network(info["prefix"])
                if len(origins) != 1 or ipaddress.ip_address(ip) not in network:
                    raise ValueError("Origine ASN ambiguë")
                asn = origins.pop()
                if not asn.isdecimal():
                    raise ValueError("ASN invalide")
                # Réutilise le nom de l'opérateur pour les autres préfixes du même réseau.
                operator = next((entry["operator"] for entry in self.asns.entries.values()
                                 if entry["asn"] == asn and float(entry["expires"]) > time.time()), "")
                if not operator:
                    try:
                        operator = str((await self.ripe("as-overview", "AS" + asn)).get("holder") or "")
                    except (OSError, ValueError, TypeError, KeyError):
                        pass
                row = {"prefix": str(network), "asn": asn, "operator": operator,
                       "expires": str(int(time.time() + CACHE_TTL))}
                self.asns.put(row)
            asn, operator = row["asn"], row["operator"]
            if asn in self.cloud_asns:
                kind = "cloud"
            else:
                ptr = await asyncio.to_thread(reverse_dns, ip)
                if any(pattern.search(ptr) for pattern in self.access_ptr.get(asn, ())):
                    kind = "residential"
                elif (asn not in self.access_ptr and any(pattern.search(ptr) for pattern in self.cloud_ptr)
                      and await asyncio.to_thread(forward_confirms, ptr, ip)):
                    kind = "cloud"
        except (OSError, ValueError, TypeError, KeyError):
            pass
        ttl = UNKNOWN_TTL if kind == "unknown" else CACHE_TTL
        self.ips.put({"ip": ip, "asn": asn, "operator": operator, "ptr": ptr,
                      "type": kind, "expires": str(int(time.time() + ttl)), "rules": self.signature})
        effective_kind = self.kind(ip)
        self.totals[effective_kind] += 1
        self.log(f"[CLASSIFICATION] {ip} AS{asn or '?'} {effective_kind} ({self.evidence(ip)})")

    async def run(self, gateway):
        next_purge = 0
        while True:
            if time.monotonic() >= next_purge:
                self.ips.compact()
                self.asns.compact()
                next_purge = time.monotonic() + 86400
            pending = {ip for ip in gateway.live.values() if not self.ips.get(ip)}
            if not pending:
                await asyncio.sleep(10)
                continue
            # Un seul worker ; aucune requête réseau sur le chemin CONNECT.
            # Sur un pool étendu, traite d'abord les IP françaises restantes,
            # puis toutes les autres IP du lot ; aucune nouvelle requête ajoutée.
            french = {ip for relay, ip in gateway.live.items()
                      if gateway.relay_countries.get(relay) == "FR"}
            for ip in sorted(pending, key=lambda address: (address not in french, address)):
                if ip in gateway.live.values():
                    await self.resolve(ip)
                await asyncio.sleep(0.25)


@dataclass
class RoutingState:
    current: tuple | None = None
    expires: float = 0
    forced_from: str | None = None
    routing_revision: int = 0
    last_used: dict = field(default_factory=dict)
    selections: int = 0
    active_tunnels: int = 0
    connect_duration: dict = field(default_factory=lambda: {200: DurationHistogram(), 502: DurationHistogram()})


class Gateway:
    def __init__(self):
        self.console = Console()
        self.live = {}
        self.relay_countries = {}
        self.active_clients = 0
        self.active_tunnels = 0
        self.started_at = time.monotonic()
        self.rejected_clients = 0
        self.selections = 0
        self.traffic_bytes = Counter()
        self.connect_duration = {code: DurationHistogram() for code in (200, 502)}
        self.relay_duration = DurationHistogram()
        self.probe_totals = Counter()
        self.fallback_probe_totals = Counter()
        self.source_totals = Counter()
        self.source_totals_by_provider = Counter()
        self.source_cache = {}
        self.source_candidates = {}
        self.failed_probes = OrderedDict()
        self.scan_cooldown_skipped = 0
        self.scan_deferred = 0
        self.probe_cursor = 0
        self.scan_completed_at = 0
        self.scan_duration = 0
        self.latencies = {}
        self.routes = {mode: RoutingState() for mode in LISTEN_PORTS}
        self.classifier = Classifier(self.console.log)
        self.recent_failures = OrderedDict()
        self.bans = {}
        self.refresh_requested = asyncio.Event()
        self.tls_context = ssl.create_default_context()
        self.sources_done = 0
        self.cycle = 0
        self.state = "démarrage"
        self.total = 0
        self.retested = 0
        self.retest_total = 0
        self.results = Counter()
        self.next_scan = 0
        self.geoip = None
        self.geoip_due = 0
        self.source_count = len(SOURCES) + len(BROAD_SOURCES)

    def observe_latency(self, relay, duration):
        previous = self.latencies.get(relay, duration)
        self.latencies[relay] = 0.60 * duration + 0.40 * previous

    def matches_mode(self, ip, mode):
        return mode == "all" or self.classifier.kind(ip) == mode

    def route_allowed(self, relay, ip, mode="all", *, fallback=False):
        if (self.live.get(relay) != ip or self.bans.get(relay, 0) > time.monotonic()
                or ip == self.routes[mode].forced_from):
            return False
        if fallback:
            return mode != "all" and self.classifier.kind(ip) == "unknown"
        return self.matches_mode(ip, mode)

    def route_candidates(self, mode, *, exclude_ip=None):
        preferred = []
        fallback = []
        for relay, ip in self.live.items():
            if ip == exclude_ip:
                continue
            if self.route_allowed(relay, ip, mode):
                preferred.append((relay, ip))
            elif self.route_allowed(relay, ip, mode, fallback=True):
                fallback.append((relay, ip))
        return preferred, fallback

    def active_bans(self, now):
        self.bans = {relay: until for relay, until in self.bans.items() if until > now}
        return self.bans

    def describe_relay(self, relay, ip):
        duration = self.latencies.get(relay)
        info = self.classifier.info(ip)
        return {"relay": str(relay), "exit_ip": ip, "country": self.relay_countries.get(relay), "type": info.get("type", "unknown"),
                "classification_evidence": self.classifier.evidence(ip),
                "asn": info.get("asn") or None, "operator": info.get("operator") or None,
                "ptr": info.get("ptr") or None, "latency_ms": round(duration * 1000, 1) if duration is not None else None}

    def metrics(self):
        """Export Prometheus agrégé, à cardinalité fixe, sans IP ni destination."""
        lines = []

        def family(name, kind, help_text, samples):
            name = "gateway_" + name
            lines.extend((f"# HELP {name} {help_text}", f"# TYPE {name} {kind}"))
            lines.extend(f"{name}{suffix} {value}" for suffix, value in samples)

        def gauge(name, help_text, value, kind="gauge"):
            family(name, kind, help_text, [("", value)])

        available = {relay: ip for relay, ip in self.live.items() if self.route_allowed(relay, ip)}
        gauge("uptime_seconds", "Time since process start.", time.monotonic() - self.started_at)
        gauge("geoip_index_bytes", "Payload bytes of the in-memory GeoIP range index.",
              self.geoip.size_bytes if self.geoip is not None else 0)
        gauge("process_cpu_seconds_total", "Total user and system CPU seconds consumed by the gateway process.",
              time.process_time(), "counter")
        # Linux (Alpine/Debian) : mémoire réellement résidente, non virtuelle.
        # Un /proc inaccessible ne doit jamais empêcher le scrape.
        try:
            with open("/proc/self/status", encoding="ascii") as status:
                for line in status:
                    field, _, value = line.partition(":")
                    if field == "VmRSS":
                        gauge("process_resident_memory_bytes", "Current resident memory of the gateway process.",
                              int(value.split()[0]) * 1024)
                    elif field == "VmHWM":
                        gauge("process_peak_resident_memory_bytes", "Peak resident memory of the gateway process.",
                              int(value.split()[0]) * 1024)
        except (OSError, ValueError, IndexError, UnicodeError):
            pass
        gauge("clients_active", "Open client connections including this scrape.", self.active_clients)
        gauge("client_limit", "Configured regular client connection limit.", MAX_CLIENTS)
        gauge("tcp_socket_buffer_requested_bytes", "Requested SO_RCVBUF and SO_SNDBUF per socket; zero uses system defaults.",
              SOCKET_BUFFER_KIB * 1024)
        gauge("clients_rejected_total", "Connections rejected by the client limit.",
              self.rejected_clients, "counter")
        gauge("tunnels_active", "Established HTTPS CONNECT tunnels.", self.active_tunnels)
        family("region_info", "gauge", "Configured geographical profile.", [(f'{{region="{REGION}"}}', 1)])
        for name, description, count in (
            ("pool_relays_by_country", "Validated relays by exit country.",
             lambda country: sum(self.relay_countries.get(relay) == country for relay in self.live)),
            ("pool_exit_ips_by_country", "Distinct validated exit IP addresses by country.",
             lambda country: len({ip for relay, ip in self.live.items() if self.relay_countries.get(relay) == country})),
        ):
            family(name, "gauge", description, [(f'{{country="{country}"}}', count(country))
                   for country in ALLOWED_COUNTRIES])
        gauge("pool_relays", "Validated relays before routing exclusions.", len(self.live))
        gauge("pool_available_relays", "Validated relays eligible for new tunnels.", len(available))
        gauge("pool_exit_ips", "Distinct eligible exit IP addresses.", len(set(available.values())))
        for name, help_text, count in (
            ("pool_relays_by_type", "Validated relays by classification.",
             lambda kind: sum(self.classifier.kind(ip) == kind for ip in self.live.values())),
            ("pool_exit_ips_by_type", "Distinct validated exit IP addresses by classification.",
             lambda kind: len({ip for ip in self.live.values() if self.classifier.kind(ip) == kind})),
        ):
            family(name, "gauge", help_text, [(f'{{type="{kind}"}}', count(kind))
                   for kind in ("residential", "cloud", "unknown")])
        country_ip_types = {}
        country_relay_types = Counter()
        country_evidence = {}
        for relay, ip in self.live.items():
            country = self.relay_countries.get(relay)
            kind = self.classifier.kind(ip)
            evidence = self.classifier.evidence(ip)
            country_relay_types[country, kind] += 1
            country_ip_types.setdefault((country, kind), set()).add(ip)
            country_evidence.setdefault((country, evidence), set()).add(ip)
        for name, description, values in (
            ("pool_relays_by_country_type", "Validated relays by country and classification.",
             lambda country, kind: country_relay_types[country, kind]),
            ("pool_exit_ips_by_country_type", "Distinct validated exit IP addresses by country and classification.",
             lambda country, kind: len(country_ip_types.get((country, kind), ()))),
        ):
            family(name, "gauge", description,
                   [(f'{{country="{country}",type="{kind}"}}', values(country, kind))
                    for country in ALLOWED_COUNTRIES for kind in ("residential", "cloud", "unknown")])
        family("pool_classification_evidence_ips", "gauge", "Distinct validated exit IPs by country and classification evidence.",
               [(f'{{country="{country}",evidence="{evidence}"}}', len(country_evidence.get((country, evidence), ())))
                for country in ALLOWED_COUNTRIES for evidence in CLASSIFICATION_EVIDENCE])
        gauge("classification_pending_ips", "Distinct validated exit IP addresses awaiting classification.",
              sum(not self.classifier.info(ip) for ip in set(self.live.values())))
        family("classification_total", "counter", "Completed exit IP classifications.",
               [(f'{{type="{kind}"}}', self.classifier.totals[kind])
                for kind in ("residential", "cloud", "unknown")])
        def available_for_mode(mode):
            preferred, fallback = self.route_candidates(mode)
            return len(preferred or fallback)

        for name, kind, help_text, value in (
            ("pool_available_relays_by_mode", "gauge", "Eligible relays in the preferred or fallback tier per mode.",
             lambda mode, route: available_for_mode(mode)),
            ("tunnels_active_by_mode", "gauge", "Active tunnels per listening mode.",
             lambda mode, route: route.active_tunnels),
            ("relay_selections_by_mode_total", "counter", "Relay selections per listening mode.",
             lambda mode, route: route.selections),
        ):
            family(name, kind, help_text, [(f'{{mode="{mode}"}}', value(mode, route))
                   for mode, route in self.routes.items()])
        family("connect_requests_by_mode_total", "counter", "Routed CONNECT requests by listening mode and outcome.",
               [(f'{{mode="{mode}",status="{code}"}}', sum(hist.buckets))
                for mode, route in self.routes.items() for code, hist in route.connect_duration.items()])
        family("pool_relays_by_protocol", "gauge", "Eligible relays per protocol.",
               [(f'{{protocol="{protocol}"}}', sum(relay.protocol == protocol for relay in available))
                for protocol in sorted(PROTOCOLS)])
        now = time.monotonic()
        gauge("bans_active", "Unexpired relay bans.", sum(until > now for until in self.bans.values()))
        gauge("relay_selections_total", "Changes to the selected relay, including initial selection.",
              self.selections, "counter")
        gauge("scan_in_progress", "Whether a relay scan is running.", int(self.state in ("sources", "tests")))
        gauge("scans_total", "Relay scans started.", self.cycle, "counter")
        gauge("scan_candidates", "Number of candidates in the current or most recent scan.", self.total)
        gauge("scan_tested", "Completed probes in the current or most recent scan.", self.results.total())
        gauge("scan_retested", "Completed retests in the current or most recent scan.", self.retested)
        gauge("scan_last_completed_timestamp_seconds", "Unix timestamp of the last completed scan.", self.scan_completed_at)
        gauge("scan_last_duration_seconds", "Duration of the last completed scan.", self.scan_duration)
        family("probes_total", "counter", "Relay probes since startup, including retests.",
               [(f'{{result="{result}"}}', self.probe_totals[result])
                for result in ("ok", "outside_fr", "outside_region", "failed")])
        family("probe_fallback_total", "counter", "Secondary ipify probes by outcome.",
               [(f'{{result="{result}"}}', self.fallback_probe_totals[result])
                for result in ("ok", "unconfirmed", "failed")])
        gauge("probe_fallback_available", "Whether the local regional ranges are available for ipify probes.",
              int(self.geoip is not None))
        family("source_fetches_total", "counter", "Source downloads since startup.",
               [(f'{{result="{result}"}}', self.source_totals[result]) for result in ("ok", "failed", "skipped")])
        providers = sorted(SOURCE_PROVIDERS.keys() | self.source_candidates.keys())
        live_counts = {name: self.source_candidates.get(name, set()) & self.live.keys() for name in providers}
        attribution = Counter(relay for relays in live_counts.values() for relay in relays)
        for name, description, value in (
            ("source_enabled", "Whether a provider is enabled.",
             lambda source: int(source in ENABLED_SOURCES)),
            ("source_candidates", "Distinct regional candidates from the provider in the last scan.",
             lambda source: len(self.source_candidates.get(source, ()))),
            ("source_live_relays", "Current validated pool relays found in that provider.",
             lambda source: len(live_counts[source])),
            ("source_unique_live_relays", "Current pool relays found in this provider alone.",
             lambda source: sum(attribution[relay] == 1 for relay in live_counts[source])),
        ):
            family(name, "gauge", description,
                   [(f'{{source="{source}"}}', value(source)) for source in providers])
        family("source_fetches_by_source_total", "counter", "Source downloads per provider and result.",
               [(f'{{source="{source}",result="{result}"}}', self.source_totals_by_provider[source, result])
                for source in providers for result in ("ok", "failed", "skipped")])
        gauge("scan_cooldown_skipped", "Previously failed candidates skipped in the current or last scan.",
              self.scan_cooldown_skipped)
        gauge("scan_deferred", "New candidates deferred by the per-scan limit.", self.scan_deferred)
        family("traffic_bytes_total", "counter", "Tunnel bytes forwarded, by direction.",
               [(f'{{direction="{direction}"}}', self.traffic_bytes[direction])
                for direction in ("upload", "download")])
        family("connect_requests_total", "counter", "Routed CONNECT requests by outcome.",
               [(f'{{status="{code}"}}', sum(histogram.buckets)) for code, histogram in self.connect_duration.items()])
        for name, help_text, histograms in (
            ("gateway_connect_duration_seconds", "Total CONNECT routing duration, including retries.",
             [(f'status="{code}"', hist) for code, hist in self.connect_duration.items()]),
            ("gateway_relay_connect_duration_seconds", "Winning relay connection duration.", [("", self.relay_duration)]),
            ("gateway_connect_duration_by_mode_seconds", "CONNECT duration by listening mode.",
             [(f'mode="{mode}",status="{code}"', hist) for mode, route in self.routes.items()
              for code, hist in route.connect_duration.items()]),
        ):
            lines.extend((f"# HELP {name} {help_text}", f"# TYPE {name} histogram"))
            for label, histogram in histograms:
                lines.extend(histogram.samples(name, label))
        return ("\n".join(lines) + "\n").encode("utf-8")

    def admin(self, action, payload, mode="all"):
        route = self.routes[mode]
        now = time.monotonic()
        if action == "proxies":
            preferred, fallback = self.route_candidates(mode)
            proxies = [self.describe_relay(relay, ip) for relay, ip in (preferred or fallback)]
            proxies.sort(key=lambda relay: (relay["latency_ms"] is None, relay["latency_ms"]))
            return 200, {"proxies": proxies, "count": len(proxies), "region": REGION}
        if action == "status":
            preferred, fallback = self.route_candidates(mode)
            current = route.current
            if current and not (self.matches_mode(current[1], mode)
                                or self.classifier.kind(current[1]) == "unknown"):
                current = None
            return 200, {
                "mode": mode,
                "region": REGION,
                "countries": list(ALLOWED_COUNTRIES),
                "current": self.describe_relay(*current) if current else None,
                "sticky_seconds": max(0, math.ceil(route.expires - now)) if current else 0,
                "rotate_from": route.forced_from,
                "available": len(preferred or fallback),
                "fallback_available": len(fallback),
                "scan": self.cycle,
                "phase": self.state,
                "refresh_queued": self.refresh_requested.is_set(),
            }
        if action == "bans":
            return 200, {"bans": [{"relay": str(relay), "seconds_left": math.ceil(until - now)}
                                  for relay, until in self.active_bans(now).items()]}
        if action == "refresh":
            self.refresh_requested.set()
            return 202, {"refresh_queued": True}
        if action == "rotate":
            if route.forced_from:
                return 202, {"rotate_from": route.forced_from}
            if not route.current:
                return 409, {"error": "Aucun relais actif à remplacer"}
            ip = route.current[1]
            if not any(self.route_candidates(mode, exclude_ip=ip)):
                return 409, {"error": "Aucune autre IP de sortie disponible"}
            route.forced_from = ip
            route.expires = 0
            route.routing_revision += 1
            return 202, {"rotate_from": ip}

        relay = parse_admin_relay(payload.get("relay"))
        if action == "unban":
            removed = self.bans.pop(relay, 0) > now
            return 200, {"relay": str(relay), "unbanned": removed}
        if action == "ban":
            seconds = payload.get("seconds")
            if type(seconds) is not int or not 1 <= seconds <= MAX_BAN_SECONDS:
                raise ValueError(f"seconds doit être un entier de 1 à {MAX_BAN_SECONDS}")
            self.active_bans(now)
            if len(self.bans) >= MAX_BANS and relay not in self.bans:
                return 409, {"error": "Limite de bannissements atteinte"}
            self.bans[relay] = now + seconds
            for state in self.routes.values():
                if state.current and state.current[0] == relay:
                    state.current = None
                    state.expires = 0
                state.routing_revision += 1
            return 200, {"relay": str(relay), "banned_seconds": seconds}
        if relay not in self.live or self.bans.get(relay, 0) > now:
            return 409, {"error": "Relais indisponible ou banni"}
        ip = self.live[relay]
        if not self.matches_mode(ip, mode):
            preferred, fallback = self.route_candidates(mode)
            if preferred or (relay, ip) not in fallback:
                return 409, {"error": "Type de relais incompatible avec ce port"}
        if route.current != (relay, ip):
            self.selections += 1
            route.selections += 1
        route.current = (relay, ip)
        route.expires = now + STICKY_TTL
        route.forced_from = None
        route.routing_revision += 1
        return 200, self.describe_relay(relay, ip)

    async def update_geoip(self):
        if time.monotonic() < self.geoip_due:
            return
        self.console.log("[GEOIP] Lecture de la base régionale")
        started = time.monotonic()
        try:
            self.geoip, release = await asyncio.to_thread(load_geoip)
        except (OSError, EOFError, ValueError, csv.Error) as error:
            self.geoip_due = time.monotonic() + 900
            self.console.log(f"[GEOIP] Échec {error}")
        else:
            cache_until = getattr(self.geoip, "cache_fresh_until", None)
            delay = 86400 if release is None else GEOIP_CACHE_TTL
            if cache_until is not None:
                delay = max(1, cache_until - time.time())
            self.geoip_due = time.monotonic() + delay
            dataset = "CSV local" if release is None else f"DB-IP Lite {release} (db-ip.com)"
            origin = ", depuis le cache disque" if cache_until is not None else ""
            self.console.log(f"[GEOIP] {dataset}{origin}, {self.geoip.count} plages {REGION}, "
                             f"{self.geoip.size_bytes / 1048576:.1f} Mio en {time.monotonic() - started:.2f} s")

    def save_relay_cache(self):
        # Petit instantané de candidats à retester, jamais un pool de confiance.
        path = CACHE_DIR / "relay-cache.csv"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            expires = int(time.time() + RELAY_CACHE_TTL)
            sources = ",".join(sorted(ENABLED_SOURCES))
            def priority(relay):
                return (self.classifier.kind(self.live[relay]) == "unknown",
                        self.latencies.get(relay, float("inf")))
            with temporary.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("relay", "country", "expires", "sources"))
                for relay in sorted(self.live, key=priority):
                    country = self.relay_countries.get(relay)
                    if country in ALLOWED_COUNTRIES:
                        writer.writerow((str(relay), country, expires, sources))
            temporary.replace(path)
        except OSError as error:
            self.console.log(f"[CACHE] Écriture des relais : {error}")

    async def restore_pool(self):
        if not ENABLED_SOURCES:
            return set()
        candidates = {}
        sources = ",".join(sorted(ENABLED_SOURCES))
        try:
            with (CACHE_DIR / "relay-cache.csv").open(encoding="utf-8", newline="") as stream:
                for row in csv.DictReader(stream):
                    try:
                        if (row["country"] not in ALLOWED_COUNTRIES or row["sources"] != sources
                                or not time.time() < float(row["expires"]) <= time.time() + RELAY_CACHE_TTL):
                            continue
                        candidates[parse_admin_relay(row["relay"])] = None
                    except (TypeError, ValueError, KeyError):
                        continue
        except FileNotFoundError:
            return set()
        except (OSError, csv.Error, UnicodeError) as error:
            self.console.log(f"[CACHE] Lecture des relais : {error}")
            return set()
        if not candidates:
            return set()
        self.console.log(f"[CACHE] Revalidation de {len(candidates)} anciens relais en parallèle des sources")
        restored = set()
        async def check(relay):
            ip, outcome, duration, country = await probe_relay(
                relay, self.tls_context, self.geoip, self.fallback_probe_totals
            )
            self.record_probe(ip, outcome)
            if ip and country in ALLOWED_COUNTRIES:
                self.live[relay] = ip
                self.relay_countries[relay] = country
                self.observe_latency(relay, duration)
                restored.add(relay)

        await self.probe_batch(candidates, check)
        self.console.log(f"[CACHE] {len(restored)}/{len(candidates)} relais remis en service")
        return restored

    async def probe_batch(self, relays, check):
        pending = iter(relays)

        async def worker():
            for relay in pending:
                await check(relay)

        concurrency = PROBE_CONCURRENCY
        if self.cycle <= 1:
            concurrency = min(concurrency, STARTUP_PROBE_CONCURRENCY)
        await asyncio.gather(*(worker() for _ in range(min(concurrency, len(relays)))))

    def record_probe(self, ip, outcome):
        self.probe_totals["ok" if ip else ("outside_fr" if REGION == "FR" else "outside_region")
                          if outcome == OUTSIDE_REGION else "failed"] += 1

    async def refresh(self):
        started = time.monotonic()
        self.cycle += 1
        self.state = "sources"
        self.sources_done = 0
        self.console.log(f"[SCAN {self.cycle}] Recherche sur {self.source_count} flux")
        download_slots = asyncio.Semaphore(SOURCE_CONCURRENCY)
        shared_relays = {relay: relay for relay in self.live}
        for _, batch in self.source_cache.values():
            for relay in batch:
                shared_relays.setdefault(relay, relay)

        async def download(name, fetch, *args):
            provider = source_provider(name)
            interval = SOURCE_PROVIDERS.get(provider, (name, True, 0))[2]
            try:
                cached = self.source_cache.get(name)
                if cached and time.monotonic() < cached[0]:
                    return name, cached[1]
                async with download_slots:
                    relays = await asyncio.to_thread(fetch, *args)
                self.source_totals["ok"] += 1
                self.source_totals_by_provider[provider, "ok"] += 1
                relays = [shared_relays.setdefault(relay, relay) for relay in relays]
                self.source_cache[name] = (time.monotonic() + interval, relays)
                self.console.log(f"[SOURCE] {name} +{len(relays)} candidats")
                return name, relays
            except (OSError, ValueError, csv.Error) as error:
                self.source_totals["failed"] += 1
                self.source_totals_by_provider[provider, "failed"] += 1
                self.source_cache[name] = (time.monotonic() + interval, [])
                self.console.log(f"[SOURCE] {name} échec {error}")
                return name, []
            finally:
                self.sources_done += 1

        async def download_broad():
            await self.update_geoip()
            if not BROAD_SOURCES:
                return []
            if self.geoip is None:
                self.sources_done += len(BROAD_SOURCES)
                self.source_totals["skipped"] += len(BROAD_SOURCES)
                for name, _, _ in BROAD_SOURCES:
                    self.source_totals_by_provider[source_provider(name), "skipped"] += 1
                self.console.log(f"[GEOIP] {len(BROAD_SOURCES)} flux mondiaux ignorés sans base régionale")
                return []
            return await asyncio.gather(*(
                download(name, fetch_broad_source, url, protocol, self.geoip)
                for name, url, protocol in BROAD_SOURCES
            ))

        async def warmup():
            return await self.restore_pool() if self.cycle == 1 else set()

        restored, broad, *batches = await asyncio.gather(
            warmup(), download_broad(), *(download(name, fetch_source, name, url) for name, url in SOURCES)
        )
        shared_relays.clear()
        known = set(self.live)
        feeds = [*batches, *broad]
        self.source_candidates = {}
        for name, batch in feeds:
            self.source_candidates.setdefault(source_provider(name), set()).update(batch)
        candidates = dict.fromkeys(self.live)
        # Entrelace les fournisseurs pour que chacun ait sa chance lors d'un gros scan.
        for batch in zip_longest(*(batch for _, batch in feeds)):
            candidates.update(dict.fromkeys(relay for relay in batch if relay is not None))
        now = time.monotonic()
        self.failed_probes = OrderedDict((relay, until) for relay, until in self.failed_probes.items()
                                         if until > now)
        new = [relay for relay in candidates if relay not in known and relay not in self.failed_probes]
        self.scan_cooldown_skipped = sum(relay not in known and relay in self.failed_probes for relay in candidates)
        new_budget = MAX_NEW_PROBES_PER_SCAN
        if restored:
            new_budget = min(new_budget, MAX_NEW_PROBES_AFTER_RESTORE)
        self.scan_deferred = max(0, len(new) - new_budget)
        if self.scan_deferred:
            offset = self.probe_cursor % len(new)
            new = new[offset:] + new[:offset]
            self.probe_cursor = offset + new_budget
        else:
            self.probe_cursor = 0
        # Réserve une fraction des sondes aux adresses déjà reconnues résidentielles.
        # Le test HTTPS demeure obligatoire : l'adresse du relais n'est qu'un indice.
        preferred = (relay for relay in new if self.classifier.kind(relay.host) == "residential")
        priority = list(islice(preferred, new_budget // 4))
        if REGION == "EU":
            french_hints = {relay for name, batch in feeds if name.endswith(" FR") for relay in batch}

            def french_candidate(relay):
                return (relay in french_hints or (self.geoip is not None and
                        self.geoip.country(ipaddress.ip_address(relay.host)) == "FR"))

            # Jusqu'à la moitié des nouvelles sondes pour des candidats FR
            # (sans empêcher les autres pays de bénéficier du reste du budget).
            reserved = max(0, new_budget // 2 - sum(map(french_candidate, priority)))
            already = set(priority)
            priority.extend(islice(
                (relay for relay in new if relay not in already and french_candidate(relay)), reserved,
            ))
        prioritized = set(priority)
        probes = [relay for relay in self.live if relay not in restored]
        probes.extend(priority)
        probes.extend(islice(
            (relay for relay in new if relay not in prioritized), new_budget - len(priority),
        ))
        self.state = "tests"
        self.total = len(probes)
        self.retested = 0
        self.retest_total = len(known - restored)
        self.results.clear()
        self.console.log(f"[SCAN {self.cycle}] {self.total} candidats uniques, {self.retest_total} à retester")
        self.console.log(f"[SCAN {self.cycle}] {self.scan_cooldown_skipped} en pause après échec, "
                         f"{self.scan_deferred} reportés")
        async def check(relay):
            ip, outcome, duration, country = await probe_relay(
                relay, self.tls_context, self.geoip, self.fallback_probe_totals
            )
            self.results[outcome] += 1
            self.record_probe(ip, outcome)
            self.retested += relay in known
            if ip:
                self.failed_probes.pop(relay, None)
                self.live[relay] = ip
                self.relay_countries[relay] = country
                self.observe_latency(relay, duration)
            else:
                ttl = FOREIGN_PROBE_TTL if outcome == OUTSIDE_REGION else FAILED_PROBE_TTL
                self.failed_probes[relay] = time.monotonic() + ttl
                self.failed_probes.move_to_end(relay)
                if len(self.failed_probes) > MAX_FAILED_PROBES:
                    self.failed_probes.popitem(last=False)
                self.live.pop(relay, None)
                self.relay_countries.pop(relay, None)
                self.latencies.pop(relay, None)
            for route in self.routes.values():
                if route.current and route.current[0] == relay and route.current[1] != ip:
                    route.current = None
                    route.expires = 0
                    route.routing_revision += 1

        await self.probe_batch(probes, check)
        self.save_relay_cache()
        live_ips = set(self.live.values())
        for route in self.routes.values():
            route.last_used = {ip: timestamp for ip, timestamp in route.last_used.items() if ip in live_ips}
        summary = ", ".join(f"{count} {result}" for result, count in self.results.most_common())
        self.console.log(f"[POOL] {len(self.live)} relais, {len(set(self.live.values()))} IP {REGION}"
                         f" | {summary or 'aucun candidat'}")
        self.next_scan = time.monotonic() + CHECK_INTERVAL
        self.state = "attente"
        self.scan_completed_at = time.time()
        self.scan_duration = time.monotonic() - started

    async def status_loop(self):
        while True:
            if self.state == "sources":
                progress = f"sources {self.sources_done}/{self.source_count}"
            elif self.state == "tests":
                done = self.results.total()
                progress = (f"tests {done}/{self.total} ({self.results['OK']} OK), "
                            f"retests {self.retested}/{self.retest_total}")
            else:
                remaining = max(0, int(self.next_scan - time.monotonic() + 0.999))
                progress = f"prochain scan dans {remaining}s" if self.next_scan else "démarrage"
            self.console.status(f"[{self.cycle}] {progress} | "
                                f"{len(self.live)} relais / {len(set(self.live.values()))} IP {REGION}")
            await asyncio.sleep(STATUS_INTERVAL)

    async def refresh_loop(self):
        while True:
            await self.refresh()
            try:
                async with asyncio.timeout(CHECK_INTERVAL):
                    await self.refresh_requested.wait()
            except TimeoutError:
                pass
            self.refresh_requested.clear()

    async def first_tunnel(self, host, port, candidates, preferred, previous_ip, mode, *, deadline, fallback=False):
        loop = asyncio.get_running_loop()
        remaining = deadline - loop.time()
        if not candidates or remaining <= 0:
            return None, 0
        attempted = 0
        winner = None
        transferred = False
        jobs = []
        failed = [asyncio.Event() for _ in candidates]

        def remember_failure(key):
            self.recent_failures[key] = time.monotonic() + RETRY_DELAY
            self.recent_failures.move_to_end(key)
            if len(self.recent_failures) > MAX_RECENT_FAILURES:
                self.recent_failures.popitem(last=False)

        async def dial(index, relay, ip):
            nonlocal attempted
            if index:
                delay = BACKUP_DELAY * index
                if preferred:
                    delay += STICKY_HEAD_START - BACKUP_DELAY
                elif ip == previous_ip and candidates[0][1] != previous_ip:
                    delay = max(delay, STICKY_HEAD_START)
                delay *= min(1.0, remaining / 3.0)
                try:
                    async with asyncio.timeout(delay):
                        await failed[index - 1].wait()
                except TimeoutError:
                    pass
            if not self.route_allowed(relay, ip, mode, fallback=fallback):
                failed[index].set()
                return None
            attempted += 1
            started = time.monotonic()
            key = (host, port, relay)
            try:
                reader, writer = await open_tunnel_via_proxy(relay, host, port)
            except asyncio.CancelledError:
                if loop.time() >= deadline:
                    remember_failure(key)
                raise
            except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
                remember_failure(key)
                failed[index].set()
                return None
            if not self.route_allowed(relay, ip, mode, fallback=fallback):
                writer.transport.abort()
                failed[index].set()
                return None
            self.recent_failures.pop(key, None)
            duration = time.monotonic() - started
            self.observe_latency(relay, duration)
            return Tunnel(relay, ip, reader, writer, duration)

        try:
            async with asyncio.timeout_at(deadline):
                async with asyncio.TaskGroup() as group:
                    jobs = [group.create_task(dial(i, relay, ip))
                            for i, (relay, ip) in enumerate(candidates)]
                    for completed in asyncio.as_completed(jobs):
                        winner = await completed
                        if winner:
                            for job in jobs:
                                if not job.done():
                                    job.cancel()
                            break
            transferred = True
            return winner, attempted
        except TimeoutError:
            return None, attempted
        finally:
            for job in jobs:
                if job.done() and not job.cancelled() and job.exception() is None:
                    tunnel = job.result()
                    if tunnel and (not transferred or tunnel is not winner):
                        tunnel.writer.transport.abort()

    async def connect(self, host, port, mode="all"):
        route = self.routes[mode]
        started = time.monotonic()
        target = authority(host, port)
        previous = route.current
        previous_expiry = route.expires
        revision = route.routing_revision
        previous_ip = route.forced_from or (previous[1] if previous else None)
        rotating = bool(route.forced_from or (previous and started >= previous_expiry))

        def rank(candidate):
            relay, ip = candidate
            cooling = self.recent_failures.get((host, port, relay), 0) > started
            return (
                cooling,
                rotating and ip == previous_ip,
                route.last_used.get(ip, 0) if rotating else 0,
                self.latencies.get(relay, math.inf),
            )

        candidates, fallback_candidates = self.route_candidates(mode)
        if fallback_candidates:
            # Privilégie les relais sans échec récent pour cette destination.
            ready = [candidate for candidate in candidates if not rank(candidate)[0]]
            fallback_ready = [candidate for candidate in fallback_candidates if not rank(candidate)[0]]
            if ready or fallback_ready:
                candidates, fallback_candidates = ready, fallback_ready

        deadline = asyncio.get_running_loop().time() + CONNECT_BUDGET

        async def try_tier(tier, attempts, until, *, fallback=False):
            sticky = bool(attempts > 0 and previous and not rotating and previous in tier and not rank(previous)[0])
            if sticky:
                selected = [previous, *nsmallest(attempts - 1, (item for item in tier if item != previous), key=rank)]
            else:
                selected = nsmallest(attempts, tier, key=rank)
            tunnel, tried = await self.first_tunnel(
                host, port, selected, sticky, previous_ip, mode, deadline=until, fallback=fallback,
            )
            if tunnel is not None and not self.route_allowed(tunnel.relay, tunnel.ip, mode, fallback=fallback):
                tunnel.writer.transport.abort()
                tunnel = None
            return tunnel, tried

        # Garde du temps et un essai pour le repli dans le budget CONNECT existant.
        preferred_deadline = deadline - CONNECT_BUDGET / 3 if fallback_candidates else deadline
        preferred_attempts = MAX_ATTEMPTS - bool(fallback_candidates)
        tunnel, tried = await try_tier(candidates, preferred_attempts, preferred_deadline)
        used_fallback = False
        if tunnel is None and fallback_candidates:
            tunnel, fallback_tried = await try_tier(fallback_candidates, MAX_ATTEMPTS - tried, deadline, fallback=True)
            tried += fallback_tried
            used_fallback = tunnel is not None
        elapsed = (time.monotonic() - started) * 1000
        if tunnel is None:
            self.connect_duration[502].observe(elapsed / 1000)
            route.connect_duration[502].observe(elapsed / 1000)
            self.console.log(f"[CONNECT] [{mode}] {target} 502 | {elapsed:.0f} ms, {tried} relais essayés")
            return None, None

        # Un autre client a pu sélectionner un relais pendant la connexion.
        now = time.monotonic()
        route.last_used[tunnel.ip] = now
        if route.routing_revision == revision and route.current == previous and route.expires == previous_expiry:
            candidate = (tunnel.relay, tunnel.ip)
            if candidate != previous or rotating:
                route.current = candidate
                route.expires = now + STICKY_TTL
                route.forced_from = None
                if candidate != previous:
                    self.selections += 1
                    route.selections += 1
                    self.console.log(f"[SWITCH] [{mode}] {tunnel.ip} via {tunnel.relay}")
        self.connect_duration[200].observe(elapsed / 1000)
        route.connect_duration[200].observe(elapsed / 1000)
        self.relay_duration.observe(tunnel.duration)
        fallback_note = " [repli unknown]" if used_fallback else ""
        self.console.log(f"[CONNECT] [{mode}] {target} 200 via {tunnel.relay} ({tunnel.ip}){fallback_note} | "
                         f"{elapsed:.0f} ms total, {tunnel.duration * 1000:.0f} ms relais, {tried} tenté(s)")
        return tunnel.reader, tunnel.writer


async def pipe(reader, writer, idle=None, traffic=None, direction=None):
    loop = asyncio.get_running_loop()
    while data := await reader.read(65536):
        if idle is not None:
            idle.reschedule(loop.time() + TUNNEL_IDLE_TIMEOUT)
        writer.write(data)
        await writer.drain()
        if traffic is not None:
            traffic[direction] += len(data)
    if writer.can_write_eof():
        writer.write_eof()
    else:
        writer.close()


async def reply(writer, status):
    if status == "200 Connection Established":
        response = f"HTTP/1.1 {status}\r\n\r\n"
    else:
        response = f"HTTP/1.1 {status}\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"
    writer.write(response.encode("ascii"))
    await writer.drain()


async def metrics_reply(writer, gateway, method):
    if method != b"GET":
        await reply(writer, "405 Method Not Allowed")
        return
    payload = gateway.metrics()
    headers = (
        "HTTP/1.1 200 OK\r\n"
        "Content-Type: text/plain; version=0.0.4; charset=utf-8\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Cache-Control: no-store\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    writer.write(headers + payload)
    await writer.drain()


async def admin_reply(writer, status, data, extra=b""):
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    headers = (
        f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\n"
        f"Content-Type: application/json; charset=utf-8\r\nContent-Length: {len(body)}\r\n"
        "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nConnection: close\r\n"
    ).encode("ascii")
    writer.write(headers + extra + b"\r\n" + body)
    await writer.drain()


def admin_local(peer, host_header):
    if not peer or not ipaddress.ip_address(peer[0]).is_loopback:
        return False
    return bool(re.fullmatch(rb"(localhost|127\.0\.0\.1|\[::1\])(:[0-9]{1,5})?",
                             host_header.lower()))


async def handle_admin(reader, writer, gateway, method, path, request, mode="all"):
    headers = {}
    for line in request.split(b"\r\n")[1:-2]:
        name, separator, value = line.partition(b":")
        name = name.lower()
        if not separator or not re.fullmatch(rb"[!#$%&'*+.^_`|~0-9a-z-]+", name):
            await admin_reply(writer, 400, {"error": "En-tête HTTP invalide"})
            return
        if name in headers and name in {b"host", b"authorization", b"content-length", b"content-type"}:
            await admin_reply(writer, 400, {"error": "En-tête HTTP dupliqué"})
            return
        headers[name] = value.strip(b" \t")

    if ADMIN_TOKEN:
        scheme, _, supplied = headers.get(b"authorization", b"").partition(b" ")
        if scheme.lower() != b"bearer" or not hmac.compare_digest(supplied, ADMIN_TOKEN):
            await admin_reply(writer, 401, {"error": "Jeton Bearer requis"}, b"WWW-Authenticate: Bearer\r\n")
            return
    elif not admin_local(writer.get_extra_info("peername"), headers.get(b"host", b"")):
        await admin_reply(writer, 403, {"error": "Administration locale sans jeton"})
        return

    action = path[len(ADMIN_PREFIX):]
    allowed = ADMIN_METHODS.get(action)
    if allowed is None:
        await admin_reply(writer, 404, {"error": "Commande inconnue"})
        return
    if method != allowed:
        await admin_reply(writer, 405, {"error": "Méthode refusée"}, b"Allow: " + allowed + b"\r\n")
        return
    if b"transfer-encoding" in headers or b"expect" in headers:
        await admin_reply(writer, 400, {"error": "En-tête HTTP non pris en charge"})
        return

    payload = {}
    if method == b"POST":
        content_type = headers.get(b"content-type", b"").partition(b";")[0].strip().lower()
        if content_type != b"application/json":
            await admin_reply(writer, 415, {"error": "Content-Type application/json requis"})
            return
        length = headers.get(b"content-length", b"")
        if not length.isdigit():
            await admin_reply(writer, 411, {"error": "Content-Length requis"})
            return
        if len(length) > 4 or int(length) > MAX_ADMIN_BODY:
            await admin_reply(writer, 413, {"error": "Corps de requête trop long"})
            return
        try:
            async with asyncio.timeout(CLIENT_TIMEOUT):
                payload = json.loads(await reader.readexactly(int(length)))
        except TimeoutError:
            await admin_reply(writer, 408, {"error": "Délai de lecture dépassé"})
            return
        except (ValueError, RecursionError, asyncio.IncompleteReadError):
            await admin_reply(writer, 400, {"error": "JSON invalide"})
            return
        if not isinstance(payload, dict):
            await admin_reply(writer, 400, {"error": "Objet JSON requis"})
            return

    action = action.decode("ascii")
    try:
        status, data = gateway.admin(action, payload, mode)
    except ValueError as error:
        status, data = 400, {"error": str(error)}
    gateway.console.log(f"[ADMIN] {method.decode('ascii')} {action} {status}")
    await admin_reply(writer, status, data)


async def handle_client(client_reader, client_writer, gateway, mode="all"):
    if gateway.active_clients >= MAX_CLIENTS + METRICS_RESERVED_CLIENTS:
        gateway.rejected_clients += 1
        try:
            async with asyncio.timeout(CLIENT_TIMEOUT):
                await reply(client_writer, "503 Service Unavailable")
        except (OSError, TimeoutError):
            pass
        finally:
            client_writer.close()
        return
    reserved = gateway.active_clients >= MAX_CLIENTS
    gateway.active_clients += 1
    upstream_writer = None
    tunnel_completed = False
    try:
        async with asyncio.timeout(CLIENT_TIMEOUT):
            request = await client_reader.readuntil(b"\r\n\r\n")
        parts = request.split(b"\r\n", 1)[0].split()
        if len(parts) != 3 or parts[2] not in (b"HTTP/1.0", b"HTTP/1.1"):
            await reply(client_writer, "400 Bad Request")
            return
        if parts[1] in (b"/metrics", b"/_gateway/metrics"):
            async with asyncio.timeout(CLIENT_TIMEOUT):
                await metrics_reply(client_writer, gateway, parts[0])
            return
        if reserved:
            gateway.rejected_clients += 1
            async with asyncio.timeout(CLIENT_TIMEOUT):
                await reply(client_writer, "503 Service Unavailable")
            return
        if parts[1].startswith(ADMIN_PREFIX):
            await handle_admin(client_reader, client_writer, gateway, parts[0], parts[1], request, mode)
            return
        if parts[0] != b"CONNECT":
            await reply(client_writer, "405 Method Not Allowed")
            return
        target = AUTHORITY.fullmatch(parts[1])
        if target is None or not 1 <= int(target[2]) <= 65535:
            await reply(client_writer, "400 Bad Request")
            return
        host = target[1].decode("ascii")
        if host.startswith("["):
            try:
                host = str(ipaddress.IPv6Address(host[1:-1]))
            except ipaddress.AddressValueError:
                await reply(client_writer, "400 Bad Request")
                return

        upstream_reader, upstream_writer = await gateway.connect(host, int(target[2]), mode)
        if upstream_writer is None:
            await reply(client_writer, "502 Bad Gateway")
            return
        await reply(client_writer, "200 Connection Established")
        client_writer.transport.set_write_buffer_limits(high=STREAM_WRITE_HIGH, low=STREAM_WRITE_LOW)
        gateway.active_tunnels += 1
        gateway.routes[mode].active_tunnels += 1
        try:
            try:
                async with asyncio.timeout(TUNNEL_IDLE_TIMEOUT) as idle:
                    async with asyncio.TaskGroup() as pipes:
                        pipes.create_task(pipe(client_reader, upstream_writer, idle, gateway.traffic_bytes, "upload"))
                        pipes.create_task(pipe(upstream_reader, client_writer, idle, gateway.traffic_bytes, "download"))
                tunnel_completed = True
            except* OSError:
                pass
        finally:
            gateway.active_tunnels -= 1
            gateway.routes[mode].active_tunnels -= 1
    except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError):
        pass
    finally:
        if upstream_writer is None:
            client_writer.close()
        elif tunnel_completed:
            upstream_writer.close()
            client_writer.close()
        else:
            # Sur timeout, erreur ou annulation, une fermeture gracieuse peut
            # laisser les files en RAM en attendant un client qui ne lit plus.
            upstream_writer.transport.abort()
            client_writer.transport.abort()
        gateway.active_clients -= 1


async def main():
    if CHECK_INTERVAL <= 0:
        raise SystemExit("GATEWAY_CHECK_INTERVAL doit être un nombre de secondes positif")
    if not math.isfinite(CONNECT_BUDGET) or CONNECT_BUDGET <= 0:
        raise SystemExit("GATEWAY_CONNECT_BUDGET doit être une durée positive en secondes")
    if MAX_CLIENTS < 1:
        raise SystemExit("GATEWAY_MAX_CLIENTS doit être un entier positif")
    if SOCKET_BUFFER_KIB != 0 and not 16 <= SOCKET_BUFFER_KIB <= 1024:
        raise SystemExit("GATEWAY_SOCKET_BUFFER_KIB doit valoir 0 ou être compris entre 16 et 1024")
    if not math.isfinite(TUNNEL_IDLE_TIMEOUT) or TUNNEL_IDLE_TIMEOUT <= 0:
        raise SystemExit("GATEWAY_IDLE_TIMEOUT doit être une durée positive en secondes")
    ports = [port for port in LISTEN_PORTS.values() if port]
    if (not LISTEN_PORT or any(not 1 <= port <= 65535 for port in ports)
            or len(set(ports)) != len(ports)):
        raise SystemExit("Les ports d'écoute doivent être valides et distincts")
    gateway = Gateway()
    async with AsyncExitStack() as stack:
        servers = []
        for mode, port in LISTEN_PORTS.items():
            if not port:
                continue
            server = await asyncio.start_server(
                lambda reader, writer, mode=mode: handle_client(reader, writer, gateway, mode),
                LISTEN_HOST, port, limit=16 * 1024, start_serving=False,
            )
            await stack.enter_async_context(server)
            for listener in server.sockets:
                configure_tcp_buffers(listener)
            servers.append(server)
            gateway.console.log(f"[GATEWAY] Proxy CONNECT {mode} sur {LISTEN_HOST}:{port}")
        try:
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(gateway.refresh_loop())
                tasks.create_task(gateway.status_loop())
                if any(LISTEN_PORTS[mode] for mode in ("residential", "cloud")):
                    tasks.create_task(gateway.classifier.run(gateway))
                for server in servers:
                    tasks.create_task(server.serve_forever())
        finally:
            gateway.console.finish()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
