# Proxy Gateway FR

Proxy HTTP `CONNECT` pour faire transiter des connexions HTTPS via des relais publics dont l’IP de sortie est en France. La passerelle actualise son pool, teste les relais en TLS, les classe par latence et bascule automatiquement en cas de panne. L’IP est conservée jusqu’à 10 minutes tant que le relais répond assez vite. Les cookies restent gérés par le navigateur ou le client HTTPS.

## Architecture

![Trajet HTTPS à gauche, de bas en haut. À droite, collecte, tests, classement des relais et suivi.](docs/architecture.svg)

## Installation

Ouvre un shell **root dans le LXC** ou sur le serveur. LXC Alpine avec OpenRC ou Debian 12+ avec systemd, Python 3.11+ installé automatiquement.

```sh
wget -qO- https://raw.githubusercontent.com/PapaPingouin/proxy-gateway-fr/main/install.sh | bash
```

Sur Alpine vierge, utilise `sh` si Bash est absent. Si le téléchargement HTTPS demande les certificats ou un client wget, installe d’abord `apk add --no-cache ca-certificates wget` (Debian : `apt-get update && apt-get install -y ca-certificates wget`).

```sh
wget -qO- https://raw.githubusercontent.com/PapaPingouin/proxy-gateway-fr/main/install.sh | sh
```

L’installateur demande l’adresse d’écoute et les trois ports (par défaut **`0.0.0.0`** sur 8887, 8888 et 8889, ports 1024 à 65535), puis le jeton API. Entrée génère un jeton aléatoire sur une première installation. Il démarre le service **`gateway`**, l’active au démarrage et vérifie que l’API répond. OpenRC ou systemd relance le processus après une sortie inattendue. Relance la même commande pour mettre à jour le script et conserver les réglages proposés, ou saisis `random` à l’invite du jeton pour le remplacer.

| Action | Alpine | Debian |
|---|---|---|
| État | `rc-service gateway status` | `systemctl status gateway` |
| Relancer | `rc-service gateway restart` | `systemctl restart gateway` |
| Logs | Syslog, tag `gateway` | `journalctl -u gateway -f` |

La configuration et le jeton sont dans `/etc/proxy-gateway-fr.env`, lisible par root. Si le pare-feu du LXC filtre les connexions entrantes, autorise le port depuis les clients prévus. Le tunnel `CONNECT` est accessible sans jeton. L’API exige le jeton après installation. Garde le port sur un réseau de confiance et utilise un tunnel SSH pour administrer à distance depuis un réseau non fiable.

## Modes de routage et classification

Une seule passerelle entretient un pool commun. Chaque port dispose de son propre relais actif, de son affinité de 10 minutes et de sa rotation.

| Port par défaut | Mode | IP admissibles |
|---:|---|---|
| 8887 | `residential` | IP d’accès résidentiel présumé |
| 8888 | `all` | Toutes les IP françaises validées, y compris `unknown` |
| 8889 | `cloud` | IP cloud / datacenter présumées |

Une IP provisoirement non classée reste utilisable sur le port `all`. Un port spécialisé renvoie `502` lorsqu’aucun relais du type demandé ne répond. La classification est indicative : un ASN ou un nom DNS ne prouve pas la nature exacte de l’abonnement.

La classification s’effectue uniquement sur l’IP de sortie française validée, en arrière-plan avec un seul worker. [RIPEstat Network Info](https://stat.ripe.net/docs/data-api/api-endpoints/network-info) fournit le préfixe et l’ASN ; AS Overview fournit le nom de l’opérateur. Les résultats ASN sont réutilisés par CIDR. Les ASN d’hébergement connus suffisent pour le mode cloud ; les ASN d’accès sont croisés avec des motifs reverse DNS (Orange/Sosh, Free, SFR/RED, Numericable, Bouygues/B&You). Pour un ASN inconnu des règles, un PTR cloud connu est aussi confirmé par résolution directe avant de classer l’IP.

**Fichiers et réglages :**

- `/opt/gateway/classification.json` : ASN et regex modifiables, initialisés à l’installation. Redémarre le service après modification ; les classifications précédentes sont alors recalculées si les règles ont changé.
- `/var/lib/proxy-gateway-fr/asn-cache.csv` : préfixe, ASN, opérateur et expiration.
- `/var/lib/proxy-gateway-fr/ip-cache.csv` : IP, ASN, opérateur, PTR, type, expiration et signature des règles.

Les caches sont chargés en mémoire, complétés par ajout en fin de fichier puis compactés chaque jour et au démarrage. La dernière entrée valide prévaut. Durée de vie : 7 jours, ou 1 heure pour `unknown`. Chaque cache est limité à 5 000 entrées, avec un maximum de 900 requêtes RIPEstat par jour de fonctionnement du processus. Aucun accès réseau ni disque n’est requis sur le chemin normal du routage pour la classification.

Les trois ports sont configurables dans `/etc/proxy-gateway-fr.env` (`GATEWAY_PORT`, `GATEWAY_RESIDENTIAL_PORT`, `GATEWAY_CLOUD_PORT`). La valeur `0` désactive un port spécialisé. Si les deux ports spécialisés sont désactivés, le worker de classification est arrêté. En lancement manuel, les deux ports secondaires valent par défaut le port principal moins/plus un ; les CSV sont dans `.gateway-cache/` à côté du script (`GATEWAY_CACHE_DIR` permet de modifier le répertoire).

## Utilisation

Configure ton client avec l’IP du serveur et le port choisi. Depuis le serveur, avec l’écoute et le port par défaut :

```sh
curl -x http://127.0.0.1:8888 https://mon-ip.eu/
```

Le premier scan peut prendre un moment. `502` signifie qu’aucun relais utilisable n’a répondu pour cette connexion. Les relais publics changent de disponibilité et le service peut démarrer avant d’en avoir validé un.

### API d’administration

Sur chacun des ports, sous `/_gateway`. Les commandes `proxies`, `status`, `rotate` et `use` concernent le mode du port interrogé. Les bannissements et les scans s’appliquent au pool commun. Les relais renvoyés incluent `type`, `asn`, `operator` et `ptr`. Exemple en root sur le serveur, avec les paramètres par défaut :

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

## Monitoring Prometheus

L’endpoint `GET /metrics` répond sur le même port que le proxy, sans jeton API et sans dépendance Python supplémentaire. `/_gateway/metrics` est aussi disponible. Les métriques sont agrégées et ne contiennent aucune IP de relais, destination ni jeton. Les autres routes d’administration gardent leur authentification. Un seul scrape sur le port principal suffit, car chaque port expose les mêmes métriques globales.

```yaml
scrape_configs:
  - job_name: proxy-gateway-fr
    scrape_interval: 15s
    metrics_path: /metrics
    static_configs:
      - targets: ['IP_DU_LXC:8888']
```

| Métrique | Information |
|---|---|
| `gateway_tunnels_active` | Tunnels HTTPS ouverts |
| `gateway_pool_relays_by_type` / `gateway_pool_exit_ips_by_type` | Relais et IP distinctes par `type` |
| `gateway_pool_available_relays_by_mode` / `gateway_tunnels_active_by_mode` | Relais éligibles et tunnels par `mode` |
| `gateway_connect_requests_by_mode_total` / `gateway_connect_duration_by_mode_seconds` | Résultats et latence par mode |
| `gateway_classification_total` / `gateway_relay_selections_by_mode_total` | Classifications et sélections cumulées |
| `gateway_pool_available_relays` / `gateway_pool_exit_ips` | Relais utilisables et IP de sortie distinctes |
| `gateway_connect_requests_total{status="200"}` / `status="502"` | Connexions réussies et échecs de routage |
| `gateway_connect_duration_seconds` | Histogramme du délai total d’ouverture d’un tunnel |
| `gateway_relay_connect_duration_seconds` | Histogramme du délai du relais retenu |
| `gateway_traffic_bytes_total` | Volume montant et descendant |
| `gateway_relay_selections_total` / `gateway_bans_active` | Changements de relais et bannissements actifs |
| `gateway_probes_total` / `gateway_source_fetches_total` | Résultats cumulés des tests et récupérations |
| `gateway_scan_last_completed_timestamp_seconds` | Dernier scan terminé (timestamp Unix) |

Deux exemples PromQL pour Grafana :

```promql
histogram_quantile(0.95, sum by (le) (rate(gateway_connect_duration_seconds_bucket{status="200"}[5m])))
```

```promql
sum(rate(gateway_connect_requests_total{status="502"}[5m]))
```

Les compteurs sont conservés en mémoire depuis le démarrage et repartent à zéro au redémarrage. Des places de connexion sont réservées pour que le scrape reste possible lorsque la limite habituelle des clients est atteinte.

La géolocalisation des listes mondiales utilise [DB-IP Lite](https://db-ip.com/db/download/ip-to-country-lite), sous licence CC BY 4.0. Chaque IP de sortie est ensuite vérifiée par une requête HTTPS.
