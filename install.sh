#!/bin/sh
# Le bloc doit être reçu intégralement avant le début de l'installation.
{
set -eu

fail() {
    printf 'Erreur : %s\n' "$*" >&2
    exit 1
}

prompt() {
    if [ "$interactive" = yes ]; then
        printf '%s' "$1" >&3
        IFS= read -r answer <&3 || answer=
    else
        answer=
    fi
}

ask_token() (
    saved_tty=$(stty -g <&3)
    trap 'stty "$saved_tty" <&3' EXIT
    trap 'exit 1' HUP INT TERM
    stty -echo <&3
    printf '%s' "$1" >&3
    IFS= read -r input <&3 || input=
    printf '\n' >&3
    printf '%s' "$input"
)

config_value() {
    if [ -f "$config" ]; then
        sed -n "s/^$1=//p" "$config" | tail -n 1
    fi
}

[ "$(id -u)" -eq 0 ] || fail "Lance l'installateur en root dans le serveur ou le LXC."
[ -r /etc/os-release ] || fail "Distribution Linux non reconnue."
. /etc/os-release
case "${ID:-}" in
    alpine)
        [ -d /run/openrc ] && command -v rc-service >/dev/null 2>&1 ||
            fail "Un système Alpine démarré avec OpenRC est requis."
        if ! /usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null ||
           ! command -v wget >/dev/null 2>&1 || [ ! -s /etc/ssl/certs/ca-certificates.crt ]; then
            apk add --no-cache python3 ca-certificates wget </dev/null
        fi
        unit=gateway.openrc
        destination=/etc/init.d/gateway
        mode=755
        ;;
    debian)
        [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1 ||
            fail "Un système Debian démarré avec systemd est requis."
        if ! /usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null ||
           ! command -v wget >/dev/null 2>&1 || [ ! -s /etc/ssl/certs/ca-certificates.crt ]; then
            apt-get update </dev/null
            DEBIAN_FRONTEND=noninteractive apt-get install -y python3 ca-certificates wget </dev/null
        fi
        unit=gateway.service
        destination=/etc/systemd/system/gateway.service
        mode=644
        ;;
    *) fail "Distribution prise en charge : Alpine ou Debian." ;;
esac
/usr/bin/python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
    fail "Python 3.11 ou plus récent est requis."

config=/etc/proxy-gateway-fr.env
program=/opt/gateway/gateway.py
download_base=https://raw.githubusercontent.com/PapaPingouin/proxy-gateway-fr/main
interactive=no
if (exec 3<>/dev/tty) 2>/dev/null; then
    exec 3<>/dev/tty
    interactive=yes
fi

previous_host=$(config_value GATEWAY_HOST)
previous_port=$(config_value GATEWAY_PORT)
previous_residential=$(config_value GATEWAY_RESIDENTIAL_PORT)
previous_cloud=$(config_value GATEWAY_CLOUD_PORT)
previous_sources=$(config_value GATEWAY_SOURCES)
previous_region=$(config_value GATEWAY_REGION)
previous_cache_dir=$(config_value GATEWAY_CACHE_DIR)
cache_dir=${previous_cache_dir:-/var/lib/proxy-gateway-fr}
case "$cache_dir" in
    /|*[!A-Za-z0-9_./-]*) fail "Répertoire de cache invalide." ;;
    /*) ;;
    *) fail "Le répertoire de cache doit être absolu." ;;
esac
saved_sources=no
if [ -f "$config" ] && grep -q '^GATEWAY_SOURCES=' "$config"; then
    saved_sources=yes
fi
token=$(config_value GATEWAY_ADMIN_TOKEN)
default_host=${previous_host:-0.0.0.0}
default_port=${previous_port:-8888}
prompt "Adresse d'écoute [$default_host] : "
host=${answer:-$default_host}
prompt "Port [$default_port] : "
port=${answer:-$default_port}
port=$(/usr/bin/python3 -c 'import sys; p=int(sys.argv[1]); assert 1024 <= p <= 65535, "Port invalide"; print(p)' "$port")
default_residential=${previous_residential:-$((port - 1))}
default_cloud=${previous_cloud:-$((port + 1))}
[ "$default_residential" -ge 1024 ] || default_residential=0
[ "$default_cloud" -le 65535 ] || default_cloud=0
prompt "Port résidentiel [$default_residential] (0 pour désactiver) : "
residential=${answer:-$default_residential}
prompt "Port cloud [$default_cloud] (0 pour désactiver) : "
cloud=${answer:-$default_cloud}
default_region=${previous_region:-FR}
prompt "Région [$default_region] (FR/EU) : "
region=$(printf '%s' "${answer:-$default_region}" | tr '[:lower:]' '[:upper:]')
case "$region" in
    FR|EU) ;;
    *) fail "Région invalide : FR ou EU." ;;
esac
if [ "$interactive" = yes ]; then
    if [ -n "$token" ]; then
        token_prompt='Jeton API (Entrée pour garder le jeton actuel, « random » pour le remplacer) : '
    else
        token_prompt='Jeton API (Entrée pour en générer un) : '
    fi
    chosen=$(ask_token "$token_prompt")
    if [ "$chosen" = random ]; then
        token=
    elif [ -n "$chosen" ]; then
        token=$chosen
    fi
fi
if [ -z "$token" ]; then
    token=$(/usr/bin/python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
fi

# Valide aussi les valeurs reprises lors d'une réinstallation.
bind=$(/usr/bin/python3 - "$host" "$port" "$residential" "$cloud" <<'PY'
import ipaddress
import re
import sys

host, *ports = sys.argv[1:]
try:
    if "%" in host:
        raise ValueError
    address = ipaddress.ip_address(host)
except ValueError:
    raise SystemExit("Adresse d'écoute IPv4 ou IPv6 invalide.")
if any(not re.fullmatch(r"[0-9]{1,5}", port) for port in ports):
    raise SystemExit("Ports invalides.")
numbers = [int(port) for port in ports]
enabled = [port for port in numbers if port]
if not numbers[0] or any(not 1024 <= port <= 65535 for port in enabled) or len(set(enabled)) != len(enabled):
    raise SystemExit("Les ports actifs doivent être distincts, de 1024 à 65535.")
print(address, *numbers)
PY
)
set -- $bind
host=$1
port=$2
residential=$3
cloud=$4
case "$token" in *[!A-Za-z0-9_-]*) fail "Le jeton accepte uniquement lettres, chiffres, _ et -." ;; esac
[ "${#token}" -ge 16 ] && [ "${#token}" -le 128 ] || fail "Le jeton doit contenir 16 à 128 caractères."

stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
trap 'exit 1' HUP INT TERM
wget -qO "$stage/gateway.py" "$download_base/gateway.py" </dev/null ||
    fail "Téléchargement de gateway.py impossible."
wget -qO "$stage/$unit" "$download_base/$unit" </dev/null ||
    fail "Téléchargement du service impossible."
/usr/bin/python3 -m py_compile "$stage/gateway.py"
if [ "$ID" = alpine ]; then
    sh -n "$stage/$unit"
fi

# Le catalogue vient de la version téléchargée de la gateway.
/usr/bin/python3 - "$stage/gateway.py" <<'PY' > "$stage/sources"
import runpy
import sys
for key, (label, default, _) in runpy.run_path(sys.argv[1])["SOURCE_PROVIDERS"].items():
    print(key, label, "yes" if default else "no", sep="|")
PY
sources=
all_sources=yes
if [ "$interactive" = yes ]; then
    while :; do
        prompt "Activer toutes les sources de proxys (y compris les facultatives) ? [O/n] : "
        case "$answer" in
            ""|o|O|oui|OUI|y|Y|yes|YES) all_sources=yes; break ;;
            n|N|non|NON|no|NO) all_sources=no; break ;;
            *) printf 'Réponds o ou n.\n' >&3 ;;
        esac
    done
elif [ "$saved_sources" = yes ]; then
    # Sans terminal, conserve les choix déjà enregistrés.
    all_sources=no
fi
if [ "$all_sources" = yes ]; then
    while IFS='|' read -r key label default; do
        sources=${sources:+$sources,}$key
    done < "$stage/sources"
else
    while IFS='|' read -r key label default; do
        if [ "$saved_sources" = yes ]; then
            case ",$previous_sources," in
                *,"$key",*) default=yes ;;
                *) default=no ;;
            esac
        fi
        if [ "$default" = yes ]; then
            choices="O/n"
        else
            choices="o/N"
        fi
        while :; do
            prompt "Activer la source $label [$choices] : "
            case "$answer" in
                "") selected=$default ;;
                o|O|oui|OUI|y|Y|yes|YES) selected=yes ;;
                n|N|non|NON|no|NO) selected=no ;;
                *) printf 'Réponds o ou n.\n' >&3; continue ;;
            esac
            break
        done
        if [ "$selected" = yes ]; then
            sources=${sources:+$sources,}$key
        fi
    done < "$stage/sources"
fi

reset_cache=no
case "${GATEWAY_RESET_CACHE:-0}" in
    1) reset_cache=yes ;;
    0) ;;
    *) fail "GATEWAY_RESET_CACHE doit valoir 0 ou 1." ;;
esac
if [ "$reset_cache" = no ] && [ -f "$config" ]; then
    while :; do
        prompt "Vider les caches (ASN, IP et relais connus) et repartir de zéro ? [o/N] : "
        case "$answer" in
            "") break ;;
            o|O|oui|OUI|y|Y|yes|YES) reset_cache=yes; break ;;
            n|N|non|NON|no|NO) break ;;
            *) printf 'Réponds o ou n.\n' >&3 ;;
        esac
    done
fi

if ! id gateway >/dev/null 2>&1; then
    case "$ID" in
        alpine) adduser -S -D -H -s /sbin/nologin gateway </dev/null ;;
        debian) useradd --system --no-create-home --shell /usr/sbin/nologin gateway </dev/null ;;
    esac
fi
if [ "$ID" = alpine ]; then
    status() { rc-service gateway status; }
else
    status() { systemctl is-active --quiet gateway.service; }
fi

old_ports=
if status >/dev/null 2>&1; then
    old_ports="$previous_port $previous_residential $previous_cloud"
fi
/usr/bin/python3 - "$host" "$port" "$residential" "$cloud" "$old_ports" <<'PY'
import socket
import sys

host, *ports, old = sys.argv[1:]
existing = set(old.split())
for port in ports:
    if port == "0":
        continue
    with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if probe.family == socket.AF_INET6:
            probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        try:
            probe.bind((host, 0 if port in existing else int(port)))
        except OSError as error:
            raise SystemExit(f"Écoute impossible sur {host}, port {port} : {error}")
PY

umask 077
printf 'GATEWAY_HOST=%s\nGATEWAY_PORT=%s\nGATEWAY_RESIDENTIAL_PORT=%s\nGATEWAY_CLOUD_PORT=%s\nGATEWAY_ADMIN_TOKEN=%s\nGATEWAY_CACHE_DIR=%s\n' "$host" "$port" "$residential" "$cloud" "$token" "$cache_dir" > "$stage/gateway.env"
printf 'GATEWAY_SOURCES=%s\nGATEWAY_REGION=%s\n' "$sources" "$region" >> "$stage/gateway.env"
if [ -f "$config" ]; then
    awk '!/^(GATEWAY_HOST|GATEWAY_PORT|GATEWAY_RESIDENTIAL_PORT|GATEWAY_CLOUD_PORT|GATEWAY_ADMIN_TOKEN|GATEWAY_CACHE_DIR|GATEWAY_SOURCES|GATEWAY_REGION)=/' "$config" >> "$stage/gateway.env"
fi
install -d -m 755 /opt/gateway
# Ne modifie pas le propriétaire d'un répertoire personnalisé déjà existant.
if [ "$cache_dir" = /var/lib/proxy-gateway-fr ] || [ ! -d "$cache_dir" ]; then
    install -d -m 700 -o gateway "$cache_dir"
fi
changed=no
unit_changed=no
if [ ! -f /opt/gateway/classification.json ]; then
    /usr/bin/python3 - "$stage/gateway.py" <<'PY' > "$stage/classification.json"
import json
import runpy
import sys
print(json.dumps(runpy.run_path(sys.argv[1])["DEFAULT_CLASSIFICATION"], indent=2, ensure_ascii=False))
PY
    install -m 644 "$stage/classification.json" /opt/gateway/classification.json
    changed=yes
fi
# Compare les fichiers préparés sans arrêter le service.
replace_if_changed() {
    if ! cmp -s "$1" "$2"; then
        install -m "$3" "$1" "$2.new"
        mv -f "$2.new" "$2"
        changed=yes
    else
        chmod "$3" "$2"
    fi
}
if ! cmp -s "$stage/$unit" "$destination"; then
    unit_changed=yes
fi
replace_if_changed "$stage/gateway.py" "$program" 644
replace_if_changed "$stage/$unit" "$destination" "$mode"
replace_if_changed "$stage/gateway.env" "$config" 600
umask 022

case "$ID" in
    alpine) rc-update add gateway default ;;
    debian)
        if [ "$unit_changed" = yes ]; then systemctl daemon-reload; fi
        systemctl enable gateway.service
        ;;
esac

# Le reset explicite intervient seulement après la préparation des fichiers,
# service arrêté : aucun worker ne peut réécrire un cache pendant la purge.
if [ "$reset_cache" = yes ]; then
    if status >/dev/null 2>&1; then
        case "$ID" in
            alpine) rc-service gateway stop ;;
            debian) systemctl stop gateway.service ;;
        esac
    fi
    rm -f "$cache_dir/ip-cache.csv" "$cache_dir/ip-cache.tmp" \
          "$cache_dir/asn-cache.csv" "$cache_dir/asn-cache.tmp" \
          "$cache_dir/relay-cache.csv" "$cache_dir/relay-cache.tmp" \
          "$cache_dir/geoip-FR.bin" "$cache_dir"/geoip-FR-*.tmp \
          "$cache_dir/geoip-EU.bin" "$cache_dir"/geoip-EU-*.tmp
    printf 'Caches effacés : nouveau scan complet.\n'
    changed=yes
fi
if status >/dev/null 2>&1; then
    if [ "$changed" = yes ]; then
        case "$ID" in
            alpine) rc-service gateway restart ;;
            debian) systemctl restart gateway.service ;;
        esac
    else
        printf 'Aucun changement : service conservé, connexions intactes.\n'
    fi
else
    case "$ID" in
        alpine) rc-service gateway start ;;
        debian) systemctl start gateway.service ;;
    esac
fi

/usr/bin/python3 - "$config" <<'PY'
import json
import sys
import time
import urllib.request

with open(sys.argv[1], encoding="utf-8") as file:
    cfg = dict(line.rstrip("\n").split("=", 1) for line in file
               if "=" in line and not line.lstrip().startswith("#"))
host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(cfg["GATEWAY_HOST"], cfg["GATEWAY_HOST"])
authority = f"[{host}]" if ":" in host else host
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for mode, name in (("all", "GATEWAY_PORT"), ("residential", "GATEWAY_RESIDENTIAL_PORT"), ("cloud", "GATEWAY_CLOUD_PORT")):
    if cfg[name] == "0":
        continue
    url = f"http://{authority}:{cfg[name]}/_gateway/status"
    request = urllib.request.Request(url, headers={"Authorization": "Bearer " + cfg["GATEWAY_ADMIN_TOKEN"]})
    for _ in range(10):
        try:
            with opener.open(request, timeout=1) as response:
                data = json.load(response)
                if response.status == 200 and data["mode"] == mode and data["region"] == cfg["GATEWAY_REGION"]:
                    break
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.5)
    else:
        raise SystemExit(f"Le service a été installé, mais le port {cfg[name]} ne répond pas. Vérifie les logs du service gateway.")
PY

printf 'Gateway démarrée sur %s : tous %s, résidentiel %s, cloud %s (région %s). Jeton API dans %s.\n' "$host" "$port" "$residential" "$cloud" "$region" "$config"
}
