# PromQL et Grafana

[← Retour au README](../README.md#monitoring-prometheus)

## Requêtes PromQL pour Grafana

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
| IP françaises par type | `sum by (type) (gateway_pool_exit_ips_by_country_type{country="FR"})` | Bar gauge / `{{type}}` |
| Justification des classifications françaises | `sum by (evidence) (gateway_pool_classification_evidence_ips{country="FR"})` | Bar gauge / `{{evidence}}` |
| IP distinctes validées par pays | `sum by (country) (gateway_pool_exit_ips_by_country)` | Geomap / `{{country}}` |
| Tunnels ouverts par mode | `sum by (mode) (gateway_tunnels_active_by_mode)` | Time series / `{{mode}}` |
| IP en attente de classification | `gateway_classification_pending_ips` | Stat |
| Bannissements actifs | `gateway_bans_active` | Stat |

Les métriques `*_by_type` et `*_by_country` comptent le pool validé (avant exclusion des relais bannis ou écartés du routage). Les modes spécialisés sont inclus dans `all` : ne pas additionner leurs valeurs pour calculer le total.

Les preuves `asn_ptr` et `asn_access` distinguent les IP résidentielles selon une correspondance ASN/PTR ou une inférence ASN. `pending` indique une IP en attente de classification ; `asn_unavailable`, `ptr_missing` et `unmatched` permettent d’expliquer les `unknown`.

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

**Ressources de la gateway (CPU et RAM)**

| Indicateur | PromQL | Unité Grafana |
|---|---|---|
| CPU du processus (1 min) | `100 * rate(gateway_process_cpu_seconds_total[1m])` | Pourcentage (0–100) |
| RAM résidente actuelle (RSS) | `gateway_process_resident_memory_bytes` | Bytes (IEC) |
| Pic de RAM résidente depuis le démarrage | `gateway_process_peak_resident_memory_bytes` | Bytes (IEC) |

Le CPU est exprimé en pourcentage d'un cœur (100 % = un cœur pleinement occupé ; peut dépasser 100 % avec plusieurs threads). Les métriques mesurent le processus Python de la gateway, non l'ensemble du LXC. Sur Alpine et Debian, la mémoire RSS et son pic viennent de `/proc/self/status` ; elles sont omises si ce fichier est inaccessible.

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

## Carte des proxys par pays (Grafana Geomap)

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
