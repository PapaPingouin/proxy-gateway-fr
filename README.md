# Proxy Gateway FR

Proxy HTTP `CONNECT` pour faire transiter des connexions HTTPS via des relais publics dont l’IP de sortie est en France ou en Europe de l’Ouest, selon le profil choisi. La passerelle actualise son pool, teste les relais en TLS, les classe par latence et bascule automatiquement en cas de panne. L’IP est conservée jusqu’à 10 minutes tant que le relais répond assez vite. Les cookies restent gérés par le navigateur ou le client HTTPS.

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

L’installateur demande l’adresse d’écoute et les trois ports (par défaut **`0.0.0.0`** sur 8887, 8888 et 8889, ports 1024 à 65535), puis le profil géographique (FR/EU), le jeton API et les fournisseurs de listes de relais à activer. Entrée génère un jeton aléatoire sur une première installation. Il démarre le service **`gateway`**, l’active au démarrage et vérifie que l’API répond. OpenRC ou systemd relance le processus après une sortie inattendue. Relance la même commande pour mettre à jour le script et conserver les réglages proposés, ou saisis `random` à l’invite du jeton pour le remplacer.

| Action | Alpine | Debian |
|---|---|---|
| État | `rc-service gateway status` | `systemctl status gateway` |
| Relancer | `rc-service gateway restart` | `systemctl restart gateway` |
| Logs | Syslog, tag `gateway` | `journalctl -u gateway -f` |

La configuration et le jeton sont dans `/etc/proxy-gateway-fr.env`, lisible par root. Si le pare-feu du LXC filtre les connexions entrantes, autorise le port depuis les clients prévus. Le tunnel `CONNECT` est accessible sans jeton. L’API exige le jeton après installation. Garde le port sur un réseau de confiance et utilise un tunnel SSH pour administrer à distance depuis un réseau non fiable.

## Région de sortie

| Profil | Pays autorisés |
|---|---|
| `FR` (par défaut) | France |
| `EU` | France, Belgique, Pays-Bas, Luxembourg, Allemagne, Suisse, Italie, Espagne, Royaume-Uni, Danemark, Norvège, Monaco, Andorre |

Le profil `EU` désigne ici une sélection géographique, pas l’Union européenne. Il concerne les trois ports et conserve un seul pool. Le pays est vérifié sur l’IP de sortie observée en HTTPS, et non uniquement sur l’adresse du relais indiquée par les listes.

Choisis le profil à l’installation/réinstallation, ou modifie `GATEWAY_REGION=EU` dans `/etc/proxy-gateway-fr.env` puis redémarre le service. Sans réglage, le mode FR reste actif. En lancement manuel : `GATEWAY_REGION=EU python3 gateway.py`.

## Sources de relais

L’installateur propose l’activation de chaque fournisseur, une question à la fois. À la réinstallation, Entrée conserve le choix précédent ; les réponses `o` et `n` permettent de le modifier. Sans terminal interactif, les valeurs précédentes sont conservées (ou les valeurs par défaut lors d’une première installation).

| Fournisseur | Identifiant | Par défaut | Flux utilisé | Fréquence minimale de récupération |
|---|---|:---:|---|---:|
| [ProxyScrape](https://github.com/ProxyScrape/free-proxy-list) | `proxyscrape` | ✅ | [FR TXT](https://raw.githubusercontent.com/ProxyScrape/free-proxy-list/main/proxies/countries/fr/data.txt) | 10 min |
| [Proxifly](https://github.com/proxifly/free-proxy-list) | `proxifly` | ✅ | [FR TXT](https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/FR/data.txt) | 10 min |
| [MrMarble](https://github.com/MrMarble/proxy-list) | `mrmarble` | ✅ | [CSV](https://raw.githubusercontent.com/MrMarble/proxy-list/main/all.csv) | 10 min |
| [monosans](https://github.com/monosans/proxy-list) | `monosans` | ✅ | [JSON](https://raw.githubusercontent.com/monosans/proxy-list/main/proxies.json) | 10 min |
| [Proxmint](https://github.com/proxmint/free-proxy-list) | `proxmint` | ✅ | [JSON](https://raw.githubusercontent.com/proxmint/free-proxy-list/main/proxies/all.json) | 10 min |
| [TheSpeedX](https://github.com/TheSpeedX/PROXY-List) | `thespeedx` | ✅ | [HTTP](https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/http.txt), [SOCKS4](https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks4.txt), [SOCKS5](https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt) | 10 min |
| [HProxy](https://github.com/hproxy-com/free-proxy-list) | `hproxy` | ✅ | [JSON live](https://raw.githubusercontent.com/hproxy-com/free-proxy-list/main/live.json) | 10 min |
| [Litport](https://github.com/litportnet/free-proxy-list) | `litport` | ✅ | [FR JSON](https://raw.githubusercontent.com/litportnet/free-proxy-list/live/proxies/countries/fr/all.json) | 10 min |
| [Proxio](https://github.com/proxio-io/proxy-list) | `proxio` | ✅ | [JSON](https://raw.githubusercontent.com/proxio-io/proxy-list/main/all.json) | 20 min |
| [Dahono](https://github.com/Dahono-com/free-proxy-list) | `dahono` | ✅ | [JSON](https://raw.githubusercontent.com/Dahono-com/free-proxy-list/main/proxies/proxies.json) | 10 min |
| [HideIP](https://github.com/zloi-user/hideip.me) | `hideip` | Facultatif | [HTTP](https://raw.githubusercontent.com/zloi-user/hideip.me/main/http.txt), [HTTPS](https://raw.githubusercontent.com/zloi-user/hideip.me/main/https.txt), [CONNECT](https://raw.githubusercontent.com/zloi-user/hideip.me/main/connect.txt), [SOCKS4](https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks4.txt), [SOCKS5](https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks5.txt) | 10 min |
| [GProxy](https://github.com/gproxynet/free-proxy-list) | `gproxy` | Facultatif | [JSON](https://raw.githubusercontent.com/gproxynet/free-proxy-list/main/proxies.json) | 30 min |
| [Proxy-Free](https://github.com/proxy-free/free-proxy-list) | `proxyfree` | ✅ | [JSON](https://raw.githubusercontent.com/proxy-free/free-proxy-list/main/proxies.json) | 30 min |
| [HProxy 48h](https://github.com/hproxy-com/free-proxy-list) | `hproxy48h` | Facultatif | [CSV élargi](https://raw.githubusercontent.com/hproxy-com/free-proxy-list/main/all.csv) | 30 min |
| [Komutan234](https://github.com/komutan234/Proxy-List-Free) | `komutan234` | Facultatif | [HTTP](https://raw.githubusercontent.com/komutan234/Proxy-List-Free/main/proxies/http.txt), [SOCKS4](https://raw.githubusercontent.com/komutan234/Proxy-List-Free/main/proxies/socks4.txt), [SOCKS5](https://raw.githubusercontent.com/komutan234/Proxy-List-Free/main/proxies/socks5.txt) | 10 min |

Les liens FR du tableau sont des exemples : en mode EU, ProxyScrape, Proxifly et Litport sont interrogés pour chaque pays autorisé. Un flux national absent (HTTP 404) est considéré comme vide. Les sources mondiales sont filtrées localement.

Les données de [Proxmint](https://proxmint.com/free-proxies) et de [Proxio](https://proxio.io) sont attribuées à leurs fournisseurs respectifs (CC BY 4.0).

Tu peux aussi modifier directement `GATEWAY_SOURCES` dans `/etc/proxy-gateway-fr.env`, puis redémarrer le service. Exemple :

```sh
GATEWAY_SOURCES=proxyscrape,proxifly,hproxy,litport,hideip
```

Le cycle automatique démarre 10 minutes après la fin du scan précédent. Modifie `GATEWAY_CHECK_INTERVAL` (en secondes) dans `/etc/proxy-gateway-fr.env` puis redémarre le service pour l’ajuster, par exemple `GATEWAY_CHECK_INTERVAL=900` pour 15 minutes. Les fréquences minimum des fournisseurs indiquées ci-dessus restent appliquées, y compris lors d’un rafraîchissement manuel.

Les résultats des fournisseurs sont gardés temporairement en mémoire entre deux récupérations. Les doublons sont éliminés et les candidats filtrés sur les pays autorisés avant les sondes HTTPS. Même en EU, le pool est limité à 512 relais et les tests à 48 simultanés. La base DB-IP ne conserve que les plages des pays autorisés. Trois téléchargements au maximum s’exécutent simultanément, et jusqu’à 768 nouveaux relais sont testés par scan, en plus des retests du pool. Les relais qui échouent sont mis en pause 10 minutes (30 minutes pour une IP explicitement hors région). L’API `refresh` déclenche un scan en respectant ces délais.

Les listes peuvent contenir les mêmes relais. Komutan234 agrège notamment ProxyScrape et TheSpeedX ; son apport exclusif peut donc être limité. Le flux HProxy 48h ajoute des candidats ayant fonctionné récemment, y compris des relais momentanément indisponibles. Il peut augmenter le nombre de sondes en échec ; les pauses après échec restent appliquées. Pour évaluer l’apport réel d’une source, compare `gateway_source_candidates`, `gateway_source_live_relays` et `gateway_source_unique_live_relays`. Ce dernier compte les relais opérationnels présents dans une seule des listes connues de la passerelle.

## Validation des relais

Le test principal ouvre un tunnel HTTPS vers [Cloudflare Trace](https://www.cloudflare.com/cdn-cgi/trace), valide le certificat TLS du site et lit l’IP de sortie et le pays. Si le site est inaccessible alors que le relais répond, une seconde sonde HTTPS interroge [ipify](https://www.ipify.org/). L’IP réellement observée est alors comparée aux plages DB-IP Lite des pays autorisés chargées localement. Sans confirmation du pays autorisé, le relais reste exclu. Un pays hors région explicitement retourné par Cloudflare ne déclenche pas de seconde sonde. Si la base DB-IP est indisponible, le test Cloudflare continue seul.

Pour SOCKS4, la passerelle tente SOCKS4a (résolution DNS distante), puis SOCKS4 classique si nécessaire (résolution IPv4 locale). Le mode fonctionnel est mémorisé pendant une heure pour éviter de répéter le double essai. Le nom TLS du site reste celui choisi par le client ou la sonde.

Les pages [FineProxy](https://fineproxy.org/fr/free-proxies/europe/france/), [Geonix](https://free.geonix.com/fr/france/) et [Free-proxy.cz](http://free-proxy.cz/fr/) ont aussi été examinées ; aucun flux stable et exploitable automatiquement n’a pu être confirmé. [ProxyCore](https://proxycore.io/docs) réserve ses exports gratuits à des jetons temporaires d’évaluation.

## Modes de routage et classification

Une seule passerelle entretient un pool commun. Chaque port dispose de son propre relais actif, de son affinité de 10 minutes et de sa rotation.

| Type de relais | 8887 Résidentiel | 8888 Tous | 8889 Cloud |
|---|:---:|:---:|:---:|
| `residential` | ✅ | ✅ | ❌ |
| `cloud` | ❌ | ✅ | ✅ |
| `unknown` | ❌ | ✅ | ❌ |

Une IP provisoirement non classée reste utilisable sur le port `all`. Un port spécialisé renvoie `502` lorsqu’aucun relais du type demandé ne répond. La classification est indicative : un ASN ou un nom DNS ne prouve pas la nature exacte de l’abonnement.

La classification s’effectue uniquement sur l’IP de sortie validée, en arrière-plan avec un seul worker. [RIPEstat Network Info](https://stat.ripe.net/docs/data-api/api-endpoints/network-info) fournit le préfixe et l’ASN ; AS Overview fournit le nom de l’opérateur. Les résultats ASN sont réutilisés par CIDR. Les ASN d’hébergement connus suffisent pour le mode cloud ; les ASN d’accès sont croisés avec des motifs reverse DNS (Orange/Sosh, Free, SFR/RED, Numericable, Bouygues/B&You). Des règles complémentaires ASN + PTR couvrent notamment [BT](https://ipinfo.io/86.189.131.10), [Virgin Media](https://ipinfo.io/ips/82.7.149.0/24), [Deutsche Telekom](https://ipinfo.io/ips/91.12.19.0/24) et [Telefónica](https://ipinfo.io/ips/81.33.80.0/24). La couverture résidentielle européenne reste partielle : un opérateur non reconnu reste `unknown` et accessible sur 8888. Pour un ASN inconnu des règles, un PTR cloud connu est aussi confirmé par résolution directe avant de classer l’IP.

**Fichiers et réglages :**

- `/opt/gateway/classification.json` : ASN et regex modifiables, initialisés à l’installation. Redémarre le service après modification ; les classifications précédentes sont alors recalculées si les règles ont changé. Les règles complémentaires intégrées sont fusionnées avec les règles locales, qui priment par ASN (une liste vide permet de désactiver une règle complémentaire). Le changement FR/EU ne réinitialise pas le cache : les anciennes classifications compatibles sont conservées.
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

Sur chacun des ports, sous `/_gateway`. Les commandes `proxies`, `status`, `rotate` et `use` concernent le mode du port interrogé. Les bannissements et les scans s’appliquent au pool commun. Les relais renvoyés incluent `country`, `type`, `asn`, `operator` et `ptr`. `status` indique aussi le profil `region` et les codes `countries` autorisés. Exemple en root sur le serveur, avec les paramètres par défaut :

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
| `gateway_region_info` | Profil géographique actif |
| `gateway_pool_relays_by_country` / `gateway_pool_exit_ips_by_country` | Relais et IP distinctes par code pays ISO (`country`) |
| `gateway_tunnels_active` | Tunnels HTTPS ouverts |
| `gateway_pool_relays_by_type` / `gateway_pool_exit_ips_by_type` | Relais et IP distinctes par `type` |
| `gateway_pool_available_relays_by_mode` / `gateway_tunnels_active_by_mode` | Relais éligibles et tunnels par `mode` |
| `gateway_connect_requests_by_mode_total` / `gateway_connect_duration_by_mode_seconds` | Résultats et latence par mode |
| `gateway_classification_pending_ips` | IP validées sans classification en cache (en attente si le worker est actif) |
| `gateway_classification_total` / `gateway_relay_selections_by_mode_total` | Classifications et sélections cumulées |
| `gateway_pool_available_relays` / `gateway_pool_exit_ips` | Relais utilisables et IP de sortie distinctes |
| `gateway_connect_requests_total{status="200"}` / `status="502"` | Connexions réussies et échecs de routage |
| `gateway_connect_duration_seconds` | Histogramme du délai total d’ouverture d’un tunnel |
| `gateway_relay_connect_duration_seconds` | Histogramme du délai du relais retenu |
| `gateway_traffic_bytes_total` | Volume montant et descendant |
| `gateway_relay_selections_total` / `gateway_bans_active` | Changements de relais et bannissements actifs |
| `gateway_probes_total` / `gateway_source_fetches_total` | Résultats cumulés des tests et récupérations (hors zone : `outside_fr` en FR, `outside_region` en EU) |
| `gateway_source_enabled` | Activation de chaque fournisseur |
| `gateway_source_candidates` / `gateway_source_live_relays` / `gateway_source_unique_live_relays` | Candidats, relais opérationnels et apport exclusif par fournisseur |
| `gateway_source_fetches_by_source_total` | Récupérations par fournisseur et résultat |
| `gateway_scan_cooldown_skipped` / `gateway_scan_deferred` | Candidats en pause et reportés au scan suivant |
| `gateway_probe_fallback_total` | Résultats des sondes de secours ipify (`ok`, `unconfirmed`, `failed`) |
| `gateway_probe_fallback_available` | Base locale régionale disponible pour la validation de secours |
| `gateway_scan_last_completed_timestamp_seconds` | Dernier scan terminé (timestamp Unix) |

### Requêtes PromQL pour Grafana

Les exemples supposent une seule passerelle scrutée sur son port principal. Si Prometheus supervise plusieurs services ou passerelles, ajoute au besoin le filtre `job="proxy-gateway-fr"` et/ou `instance="IP_DU_LXC:8888"` dans les sélecteurs de métriques. Les sommes d’IP distinctes ne dédupliquent pas les IP entre plusieurs passerelles.

**Pool et disponibilité**

| Indicateur | PromQL | Panneau / légende |
|---|---|---|
| Relais validés | `gateway_pool_relays` | Stat |
| Relais disponibles | `gateway_pool_available_relays` | Stat |
| IP de sortie distinctes disponibles | `gateway_pool_exit_ips` | Stat |
| Relais validés par type | `sum by (type) (gateway_pool_relays_by_type)` | Bar gauge / `{{type}}` |
| IP distinctes validées par type | `sum by (type) (gateway_pool_exit_ips_by_type)` | Time series / `{{type}}` |
| Relais disponibles par port/mode | `sum by (mode) (gateway_pool_available_relays_by_mode)` | Bar gauge / `{{mode}}` |
| Relais validés par pays | `sum by (country) (gateway_pool_relays_by_country)` | Bar gauge / `{{country}}` |
| IP distinctes validées par pays | `sum by (country) (gateway_pool_exit_ips_by_country)` | Geomap / `{{country}}` |
| Tunnels ouverts par mode | `sum by (mode) (gateway_tunnels_active_by_mode)` | Time series / `{{mode}}` |
| IP en attente de classification | `gateway_classification_pending_ips` | Stat |
| Bannissements actifs | `gateway_bans_active` | Stat |

Les métriques `*_by_type` et `*_by_country` comptent le pool validé (avant exclusion des relais bannis ou écartés du routage). Les modes spécialisés sont inclus dans `all` : ne pas additionner leurs valeurs pour calculer le total.

**Recherche et tests**

| Indicateur | PromQL | Panneau / légende |
|---|---|---|
| Total des tests depuis le démarrage | `sum(gateway_probes_total)` | Stat |
| Tests sur les dernières 24 h | `sum(increase(gateway_probes_total[24h]))` | Stat |
| Tests par résultat sur 1 h | `sum by (result) (increase(gateway_probes_total[1h]))` | Bar gauge / `{{result}}` |
| Avancement du scan (%) | `100 * gateway_scan_tested / clamp_min(gateway_scan_candidates, 1)` | Gauge (0–100) |
| Relais retestés au dernier scan | `gateway_scan_retested` | Stat |
| Scans réalisés depuis le démarrage | `gateway_scans_total` | Stat |
| Temps écoulé depuis le dernier scan terminé | `time() - (gateway_scan_last_completed_timestamp_seconds > 0)` | Stat (secondes) |
| Relais validés provenant de chaque fournisseur | `sum by (source) (gateway_source_live_relays)` | Bar gauge / `{{source}}` |
| Apport exclusif par fournisseur | `sum by (source) (gateway_source_unique_live_relays)` | Bar gauge / `{{source}}` |

Un test initial ou un retest compte pour une sonde : le cumul ne représente pas un nombre de proxys uniques. `increase()` tient compte des remises à zéro des compteurs et extrapole les valeurs sur la période.

**Trafic, performance et erreurs**

| Indicateur | PromQL | Unité Grafana |
|---|---|---|
| Débit par direction (5 min) | `8 * sum by (direction) (rate(gateway_traffic_bytes_total[5m]))` | bits/s |
| Volume transféré par direction (24 h) | `sum by (direction) (increase(gateway_traffic_bytes_total[24h]))` | bytes |
| Volume transféré depuis le démarrage | `sum(gateway_traffic_bytes_total)` | bytes |
| Connexions réussies/s | `sum(rate(gateway_connect_requests_total{status="200"}[5m]))` | req/s |
| Échecs de routage/s | `sum(rate(gateway_connect_requests_total{status="502"}[5m]))` | req/s |
| Changements de relais sur 1 h | `sum(increase(gateway_relay_selections_total[1h]))` | nombre |

Latence d’ouverture d’un tunnel réussi (p95, en millisecondes) :

```promql
1000 * histogram_quantile(0.95, sum by (le) (rate(gateway_connect_duration_seconds_bucket{status="200"}[5m])))
```

Taux de réussite des connexions (%), par mode :

```promql
100 * sum by (mode) (rate(gateway_connect_requests_by_mode_total{status="200"}[5m]))
    / (sum by (mode) (rate(gateway_connect_requests_by_mode_total[5m])) > 0)
```

Le taux reste sans valeur lorsqu’aucune connexion n’a eu lieu sur la période. Pour le débit, utilise un panneau Time series avec la légende `{{direction}}` (upload/download). Le débit mesure le trafic observé, pas la capacité maximale du réseau.

### Carte des proxys par pays (Grafana Geomap)

Le mode EU expose déjà les codes ISO à deux lettres dans le label `country`. Aucun plugin supplémentaire ni changement de la passerelle n’est nécessaire. Pour une carte avec des cercles proportionnels au nombre d’IP de sortie distinctes, ajoute un panneau **Geomap** et utilise cette requête :

```promql
sum by (country) (gateway_pool_exit_ips_by_country) > 0
```

1. Dans l’éditeur Prometheus, sélectionne **Format = Table**, **Type = Instant** pour obtenir une ligne par pays.
2. Dans le panneau **Geomap**, ajoute une couche **Markers**.
3. Configure **Location mode = Lookup**, **Lookup field = country**, **Gazetteer = Countries**.
4. Configure **Size** sur le champ numérique `Value` (taille variable, par exemple de 5 à 35 px) et active les info-bulles. Si le champ `country` apparaît seulement comme label, utilise la transformation **Labels to fields**.
5. Centre la carte sur l’Europe de l’Ouest (latitude 49, longitude 5, zoom 4 environ).

Pour compter les relais plutôt que les IP distinctes, remplace la métrique par `gateway_pool_relays_by_country`. Le filtre `> 0` masque les pays sans relais. En FR, seul le marqueur français peut apparaître. Les marqueurs représentent des pays, pas la position exacte des proxys.

Voir la [documentation Geomap de Grafana](https://grafana.com/docs/grafana/latest/visualizations/panels-visualizations/visualizations/geomap/).

Les compteurs sont conservés en mémoire depuis le démarrage et repartent à zéro au redémarrage. Des places de connexion sont réservées pour que le scrape reste possible lorsque la limite habituelle des clients est atteinte.

La géolocalisation des listes mondiales utilise [DB-IP Lite](https://db-ip.com/db/download/ip-to-country-lite), sous licence CC BY 4.0. Chaque IP de sortie est ensuite vérifiée par une requête HTTPS.
