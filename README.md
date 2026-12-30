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

### Réinstallation et caches

À la réinstallation, l’installateur propose `Vider les caches (ASN, IP et relais connus) et repartir de zéro ? [o/N]`. Par défaut (Entrée), il conserve les caches et les réglages. Réponds `o` pour reconstruire le pool, la classification et l’index GeoIP à partir de zéro. Le fichier `classification.json`, les sources, les ports et le jeton API sont conservés, sauf si tu modifies leurs choix.

Sans terminal interactif, les caches sont conservés, sauf demande explicite :

```sh
wget -qO- https://raw.githubusercontent.com/PapaPingouin/proxy-gateway-fr/main/install.sh | GATEWAY_RESET_CACHE=1 sh
```

L’installateur prépare et valide les téléchargements avant toute interruption. Si les fichiers et réglages sont inchangés et que le service fonctionne, il ne redémarre pas le processus. Si une mise à jour ou une purge impose un redémarrage, les tunnels existants sont interrompus. Hors purge, les relais du dernier scan sont retestés en parallèle du chargement des sources, pour remettre rapidement les premiers relais valides en service. Cette reprise devient disponible après un premier scan complet avec cette version ; aucune IP n’est utilisée sans nouvelle validation.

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

L’installateur propose d’abord **d’activer toutes les sources**, y compris les facultatives (Entrée ou `o`). Réponds `n` pour les choisir une à une. Dans ce cas, les choix précédents sont proposés à la réinstallation ; le tableau indique les choix initiaux en mode individuel. Sans terminal interactif, les valeurs précédentes sont conservées, ou toutes les sources sont activées lors d’une première installation.

| Fournisseur | Identifiant | Choix individuel initial | Flux utilisé | Fréquence minimale de récupération |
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

La passerelle lit les flux JSON, CSV et texte progressivement. Elle filtre les candidats par pays et déduplique chaque relais par protocole, adresse et port. Un même relais peut être attribué à plusieurs fournisseurs, avec un seul objet partagé en mémoire et une seule sonde par scan.

Les flux restent limités à 8 Mio par réponse. Le nombre de relais retenus par source et la taille du pool validé suivent les résultats disponibles. Les scans lancent trois téléchargements au maximum en parallèle et utilisent jusqu’à 48 travailleurs de sondage. Au démarrage, 24 sondes au maximum s’exécutent en même temps. Le premier scan teste jusqu’à 192 nouveaux candidats si des relais sont restaurés. Les autres scans traitent jusqu’à 768 nouveaux candidats, en plus des retests du pool. Les candidats en attente passent sur les cycles suivants. En EU, jusqu’à la moitié du budget de nouvelles sondes peut servir à des candidats français lorsqu’ils sont disponibles. Le test HTTPS vérifie le pays de sortie. Les relais en échec sont mis en pause 10 minutes, ou 30 minutes si leur sortie est explicitement hors région. L’API `refresh` respecte ces délais.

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
| `unknown` | En repli | ✅ | En repli |

Les ports spécialisés essaient en priorité les relais du type demandé. Si aucun candidat n’est disponible pour la destination ou si les tentatives prioritaires échouent, ils essaient les relais `unknown` dans le même budget CONNECT. Dès qu’un relais du type demandé fonctionne, les nouvelles connexions reprennent sur ce type. Les bannissements et l’exclusion de l’IP lors d’une rotation s’appliquent aussi au repli. Le port renvoie `502` si aucun des deux groupes ne répond. La classification est indicative : un ASN ou un nom DNS ne prouve pas la nature exacte de l’abonnement.

La classification s’effectue uniquement sur l’IP de sortie validée, en arrière-plan avec un seul worker. [RIPEstat Network Info](https://stat.ripe.net/docs/data-api/api-endpoints/network-info) fournit le préfixe et l’ASN ; AS Overview fournit le nom de l’opérateur. Les résultats ASN sont réutilisés par CIDR. Les ASN d’hébergement connus suffisent pour le mode cloud ; les ASN d’accès sont croisés avec des motifs reverse DNS (Orange/Sosh, Free, SFR/RED, Numericable, Bouygues/B&You). Des règles complémentaires ASN + PTR couvrent notamment [BT](https://ipinfo.io/86.189.131.10), [Virgin Media](https://ipinfo.io/ips/82.7.149.0/24), [Deutsche Telekom](https://ipinfo.io/ips/91.12.19.0/24) et [Telefónica](https://ipinfo.io/ips/81.33.80.0/24). La couverture résidentielle européenne reste partielle : un opérateur non reconnu reste `unknown`, utilisable sur 8888 et en repli sur les ports spécialisés. Pour un ASN inconnu des règles, un PTR cloud connu est aussi confirmé par résolution directe avant de classer l’IP.

**Politique résidentielle (sans nouvelle dépendance) :**

- `GATEWAY_RESIDENTIAL_POLICY=isp` (par défaut) : conserve les classifications ASN + PTR, et accepte aussi une IP appartenant à un ASN d’accès répertorié si son PTR est absent ou présente un motif d’abonné. Un PTR de cloud, serveur, entreprise, routeur ou autre indice d’infrastructure n’est pas accepté par ce mécanisme.
- `GATEWAY_RESIDENTIAL_POLICY=strict` : exige une correspondance ASN + PTR d’abonné connue, comme auparavant. Modifie la variable dans `/etc/proxy-gateway-fr.env` puis redémarre.

L’inférence ASN couvre les réseaux d’accès fixes et mobiles des principaux opérateurs, notamment [Orange](https://ipinfo.io/AS3215), [Free Mobile](https://ipinfo.io/AS51207), [Proximus](https://ipinfo.io/AS5432), [Telenet](https://ipinfo.io/AS6848), [KPN](https://ipinfo.io/AS1136), [Vodafone DE](https://ipinfo.io/AS3209), [TIM](https://ipinfo.io/AS3269), [Sky](https://ipinfo.io/AS5607), [Swisscom](https://ipinfo.io/AS3303), [Telenor](https://ipinfo.io/AS2119), [TDC](https://www.iplocate.io/AS3292), [POST Luxembourg](https://ipinfo.io/AS6661), [Monaco Telecom](https://ipinfo.io/AS6758) et [Andorra Telecom](https://ipinfo.io/AS6752). Ce sont des indices de réseau d’accès, et non une preuve d’abonnement particulier : ces réseaux peuvent aussi desservir des entreprises.

L’API indique `classification_evidence` : `asn_ptr` (règle d’accès ASN + PTR), `asn_access` (inférence), `cloud_asn`, `cloud_ptr`, `pending`, `asn_unavailable`, `ptr_missing` ou `unmatched`. Les IP en attente ou non reconnues ne deviennent pas automatiquement résidentielles. La politique ISP réutilise les observations ASN/PTR valides du cache, même si leur type strict était `unknown`.

**Fichiers et réglages :**

- `/opt/gateway/classification.json` : ASN et regex modifiables, initialisés à l’installation. Redémarre le service après modification ; les classifications précédentes sont alors recalculées si les règles ont changé. Les règles complémentaires intégrées sont fusionnées avec les règles locales, qui priment par ASN (une liste vide permet de désactiver une règle complémentaire). La clé facultative `access_asns` permet de remplacer la liste des ASN d'accès autorisés pour l’inférence (tableau d'ASN ; `[]` la désactive). Le changement FR/EU ne réinitialise pas le cache : les anciennes classifications compatibles sont conservées.
- `/var/lib/proxy-gateway-fr/asn-cache.csv` : préfixe, ASN, opérateur et expiration.
- `/var/lib/proxy-gateway-fr/ip-cache.csv` : IP, ASN, opérateur, PTR, type, expiration et signature des règles.
- `/var/lib/proxy-gateway-fr/relay-cache.csv` : instantané des derniers relais validés (24 h). Au démarrage, ils sont retestés avant toute utilisation, en parallèle de la récupération des sources. Un changement de sélection des fournisseurs ignore cet instantané.

Les caches de classification sont chargés en mémoire, complétés par ajout en fin de fichier puis compactés chaque jour et au démarrage. La dernière entrée valide prévaut. Durée de vie : 7 jours, ou 1 heure pour `unknown`. Chaque cache est limité à 5 000 entrées, avec un maximum de 900 requêtes RIPEstat par jour de fonctionnement du processus. Aucun accès réseau ni disque n’est requis sur le chemin normal du routage pour la classification.

La gateway demande par défaut un tampon TCP de 64 Kio par direction sur ses sockets client et relais. Cette valeur se règle avec `GATEWAY_SOCKET_BUFFER_KIB` (de 16 à 1024, ou `0` pour les réglages système), dans `/etc/proxy-gateway-fr.env` puis en redémarrant. Un petit tampon peut réduire le débit sur les liens à forte latence. Les connexions abandonnées sont fermées immédiatement pour libérer leurs files réseau.

Les trois ports sont configurables dans `/etc/proxy-gateway-fr.env` (`GATEWAY_PORT`, `GATEWAY_RESIDENTIAL_PORT`, `GATEWAY_CLOUD_PORT`). La valeur `0` désactive un port spécialisé. Si les deux ports spécialisés sont désactivés, le worker de classification est arrêté. En lancement manuel, les deux ports secondaires valent par défaut le port principal moins/plus un ; les CSV sont dans `.gateway-cache/` à côté du script (`GATEWAY_CACHE_DIR` permet de modifier le répertoire).

## Utilisation

Configure ton client avec l’IP du serveur et le port choisi. Depuis le serveur, avec l’écoute et le port par défaut :

```sh
curl -x http://127.0.0.1:8888 https://mon-ip.eu/
```

Le premier scan peut prendre un moment. `502` signifie qu’aucun relais utilisable n’a répondu pour cette connexion. Les relais publics changent de disponibilité et le service peut démarrer avant d’en avoir validé un.

### API d’administration

Sur chacun des ports, sous `/_gateway`. Les commandes `proxies`, `status`, `rotate` et `use` concernent le mode du port interrogé. Les bannissements et les scans s’appliquent au pool commun. Les relais renvoyés incluent `country`, `type`, `classification_evidence`, `asn`, `operator` et `ptr`. Sur les ports spécialisés, `proxies` affiche les relais du type demandé s’il en existe, sinon les relais `unknown`. `status` indique aussi le profil `region`, les codes `countries` autorisés et le nombre de relais de repli (`fallback_available`). Exemple en root sur le serveur, avec les paramètres par défaut :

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
| `gateway_process_cpu_seconds_total` | Temps CPU utilisateur + système du processus (compteur en secondes) |
| `gateway_geoip_index_bytes` | Taille des plages IPv4 et IPv6 de l’index GeoIP en mémoire |
| `gateway_tcp_socket_buffer_requested_bytes` | Taille demandée par direction des tampons TCP par socket (0 = réglages système) |
| `gateway_process_resident_memory_bytes` | RAM résidente actuelle (RSS, octets) |
| `gateway_process_peak_resident_memory_bytes` | Pic de RAM résidente depuis le démarrage (octets) |
| `gateway_region_info` | Profil géographique actif |
| `gateway_pool_relays_by_country` / `gateway_pool_exit_ips_by_country` | Relais et IP distinctes par code pays ISO (`country`) |
| `gateway_tunnels_active` | Tunnels HTTPS ouverts |
| `gateway_pool_relays_by_country_type` / `gateway_pool_exit_ips_by_country_type` | Relais et IP distinctes par pays et type |
| `gateway_pool_classification_evidence_ips` | IP distinctes par pays et justification de leur classification |
| `gateway_pool_relays_by_type` / `gateway_pool_exit_ips_by_type` | Relais et IP distinctes par `type` |
| `gateway_pool_available_relays_by_mode` / `gateway_tunnels_active_by_mode` | Relais du groupe prioritaire disponible et tunnels par `mode` |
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

### Exemples PromQL et carte Grafana

[Consulter les requêtes prêtes à copier et la configuration Geomap](docs/promql.md) (pool, tests, trafic, latence, erreurs, carte par pays).

Les tests de reprise des relais au démarrage sont comptés dans `gateway_probes_total`, mais pas dans les indicateurs d’avancement du scan de nouvelles sources. Les compteurs sont conservés en mémoire depuis le démarrage et repartent à zéro au redémarrage. Des places de connexion sont réservées pour que le scrape reste possible lorsque la limite habituelle des clients est atteinte.

La géolocalisation des listes mondiales utilise [DB-IP Lite](https://db-ip.com/db/download/ip-to-country-lite), sous licence CC BY 4.0. La passerelle conserve un index binaire compact des plages régionales. Le cache disque `geoip-FR.bin` ou `geoip-EU.bin` est réutilisé pendant sept jours, y compris après un redémarrage. Chaque IP de sortie est ensuite vérifiée par une requête HTTPS.
