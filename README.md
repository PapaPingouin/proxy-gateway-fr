# Proxy Gateway FR

Proxy HTTP `CONNECT` pour faire transiter des connexions HTTPS via des relais publics dont l’IP de sortie est en France. La passerelle actualise son pool, teste les relais en TLS, les classe par latence et bascule automatiquement en cas de panne. L’IP est conservée jusqu’à 10 minutes tant que le relais répond assez vite. Les cookies restent gérés par le navigateur ou le client HTTPS.

## Architecture

```mermaid
flowchart BT
    client[Client HTTPS]
    site[Site de destination]
    sources[Listes de relais publics]
    admin[API d’administration]

    subgraph gateway["Proxy Gateway FR · port 8888"]
        scan["Collecte et déduplication"]
        health["Tests et retests HTTPS · pays et latence"]
        pool["Pool français · classement par latence"]
        route["Sélection du relais · affinité jusqu’à 10 min"]
        status["Suivi · scans, retests et latence"]

        scan --> health --> pool --> route
        health -.-> status
        route -.-> status
    end

    client -->|CONNECT| route
    sources --> scan
    admin -.->|Rotation forcée ou ban| route
    route -->|Rotation ou basculement automatique| relay[Relais français sélectionné]
    relay -->|IP de sortie| site
    client ~~~ sources
    client ~~~ admin
```

## Installation

Ouvre un shell **root dans le LXC** ou sur le serveur. LXC Alpine avec OpenRC ou Debian 12+ avec systemd, Python 3.11+ installé automatiquement.

```sh
wget -qO- https://raw.githubusercontent.com/PapaPingouin/proxy-gateway-fr/main/install.sh | bash
```

Sur Alpine vierge, utilise `sh` si Bash est absent. Si le téléchargement HTTPS demande les certificats ou un client wget, installe d’abord `apk add --no-cache ca-certificates wget` (Debian : `apt-get update && apt-get install -y ca-certificates wget`).

```sh
wget -qO- https://raw.githubusercontent.com/PapaPingouin/proxy-gateway-fr/main/install.sh | sh
```

L’installateur demande l’adresse d’écoute et le port (par défaut **`0.0.0.0:8888`**, ports 1024 à 65535), puis le jeton API. Entrée génère un jeton aléatoire sur une première installation. Il démarre le service **`gateway`**, l’active au démarrage et vérifie que l’API répond. OpenRC ou systemd relance le processus après une sortie inattendue. Relance la même commande pour mettre à jour le script et conserver les réglages proposés, ou saisis `random` à l’invite du jeton pour le remplacer.

| Action | Alpine | Debian |
|---|---|---|
| État | `rc-service gateway status` | `systemctl status gateway` |
| Relancer | `rc-service gateway restart` | `systemctl restart gateway` |
| Logs | Syslog, tag `gateway` | `journalctl -u gateway -f` |

La configuration et le jeton sont dans `/etc/proxy-gateway-fr.env`, lisible par root. Si le pare-feu du LXC filtre les connexions entrantes, autorise le port depuis les clients prévus. Le tunnel `CONNECT` est accessible sans jeton. L’API exige le jeton après installation. Garde le port sur un réseau de confiance et utilise un tunnel SSH pour administrer à distance depuis un réseau non fiable.

## Utilisation

Configure ton client avec l’IP du serveur et le port choisi. Depuis le serveur, avec l’écoute et le port par défaut :

```sh
curl -x http://127.0.0.1:8888 https://mon-ip.eu/
```

Le premier scan peut prendre un moment. `502` signifie qu’aucun relais utilisable n’a répondu pour cette connexion. Les relais publics changent de disponibilité et le service peut démarrer avant d’en avoir validé un.

### API d’administration

Même port que le proxy, sous `/_gateway`. Exemple en root sur le serveur, avec les paramètres par défaut :

```sh
. /etc/proxy-gateway-fr.env
api=http://127.0.0.1:8888/_gateway
curl -H "Authorization: Bearer $GATEWAY_ADMIN_TOKEN" "$api/proxies"
curl -H "Authorization: Bearer $GATEWAY_ADMIN_TOKEN" --json '{}' "$api/rotate"
```

| Commande | Effet | Corps JSON |
|---|---|---|
| `GET /proxies` | Relais disponibles, IP de sortie et latence | |
| `GET /status` | Relais actif et état des scans | |
| `GET /bans` | Bannissements en cours | |
| `POST /rotate` | Change d’IP au prochain tunnel | `{}` |
| `POST /use` | Donne la priorité à un relais | `{"relay":"…"}` |
| `POST /ban` | Bannit temporairement un relais | `{"relay":"…","seconds":600}` |
| `POST /unban` | Lève un bannissement | `{"relay":"…"}` |
| `POST /refresh` | Demande un nouveau scan | `{}` |

Copie la valeur exacte de `relay` renvoyée par `/proxies`. Les changements concernent les nouveaux tunnels. Les bannissements sont gardés en mémoire jusqu’à expiration ou redémarrage.

La géolocalisation des listes mondiales utilise [DB-IP Lite](https://db-ip.com/db/download/ip-to-country-lite), sous licence CC BY 4.0. Chaque IP de sortie est ensuite vérifiée par une requête HTTPS.
