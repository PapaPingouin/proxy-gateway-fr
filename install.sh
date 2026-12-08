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
        apk add --no-cache python3 ca-certificates wget </dev/null
        unit=gateway.openrc
        destination=/etc/init.d/gateway
        mode=755
        ;;
    debian)
        [ -d /run/systemd/system ] && command -v systemctl >/dev/null 2>&1 ||
            fail "Un système Debian démarré avec systemd est requis."
        apt-get update </dev/null
        DEBIAN_FRONTEND=noninteractive apt-get install -y python3 ca-certificates wget </dev/null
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
token=$(config_value GATEWAY_ADMIN_TOKEN)
default_host=${previous_host:-0.0.0.0}
default_port=${previous_port:-8888}
prompt "Adresse d'écoute [$default_host] : "
host=${answer:-$default_host}
prompt "Port [$default_port] : "
port=${answer:-$default_port}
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
bind=$(/usr/bin/python3 - "$host" "$port" <<'PY'
import ipaddress
import re
import sys

host, port = sys.argv[1:]
try:
    if "%" in host:
        raise ValueError
    address = ipaddress.ip_address(host)
except ValueError:
    raise SystemExit("Adresse d'écoute IPv4 ou IPv6 invalide.")
if not re.fullmatch(r"[0-9]{1,5}", port) or not 1024 <= int(port) <= 65535:
    raise SystemExit("Le port doit être compris entre 1024 et 65535.")
print(f"{address} {int(port)}")
PY
)
host=${bind% *}
port=${bind#* }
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

probe_port=$port
if status >/dev/null 2>&1 && [ "$previous_port" = "$port" ]; then
    probe_port=0
fi
/usr/bin/python3 - "$host" "$probe_port" <<'PY'
import socket
import sys

host, port = sys.argv[1:]
with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
    probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if probe.family == socket.AF_INET6:
        probe.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    try:
        probe.bind((host, int(port)))
    except OSError as error:
        raise SystemExit(f"Écoute impossible sur {host}, port {port} : {error}")
PY

umask 077
printf 'GATEWAY_HOST=%s\nGATEWAY_PORT=%s\nGATEWAY_ADMIN_TOKEN=%s\n' "$host" "$port" "$token" > "$stage/gateway.env"
install -d -m 755 /opt/gateway
# Déplace chaque fichier depuis le même système de fichiers que sa destination.
install -m 644 "$stage/gateway.py" "$program.new"
mv -f "$program.new" "$program"
install -m "$mode" "$stage/$unit" "$destination.new"
mv -f "$destination.new" "$destination"
install -m 600 "$stage/gateway.env" "$config.new"
mv -f "$config.new" "$config"
# Laisse les fichiers du service lisibles par son compte non privilégié.
umask 022

case "$ID" in
    alpine)
        rc-update add gateway default
        if status >/dev/null 2>&1; then
            rc-service gateway restart
        else
            rc-service gateway start
        fi
        ;;
    debian)
        systemctl daemon-reload
        systemctl enable gateway.service
        systemctl restart gateway.service
        ;;
esac

/usr/bin/python3 - "$config" <<'PY'
import sys
import time
import urllib.request

with open(sys.argv[1], encoding="utf-8") as file:
    cfg = dict(line.rstrip("\n").split("=", 1) for line in file)
host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(cfg["GATEWAY_HOST"], cfg["GATEWAY_HOST"])
authority = f"[{host}]" if ":" in host else host
url = f"http://{authority}:{cfg['GATEWAY_PORT']}/_gateway/status"
request = urllib.request.Request(url, headers={"Authorization": "Bearer " + cfg["GATEWAY_ADMIN_TOKEN"]})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for _ in range(10):
    try:
        with opener.open(request, timeout=1) as response:
            if response.status == 200:
                break
    except OSError:
        time.sleep(0.5)
else:
    raise SystemExit("Le service a été installé, mais l'API ne répond pas. Vérifie les logs du service gateway.")
PY

printf 'Gateway démarrée sur %s, port %s. Jeton API dans %s (root uniquement).\n' "$host" "$port" "$config"
}
