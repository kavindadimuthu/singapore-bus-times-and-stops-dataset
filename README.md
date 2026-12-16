# Singapore LTA bus networks

This repository contains Singapore bus stop and route snapshots and two 40-node networks prepared for reinforcement learning. Both packaged networks use September 2026 weekday passenger demand averaged over 22 days.

## Use the prepared networks

| Network | Start here | Dashboard |
| --- | --- | --- |
| v6 | [v6 export](data/processed/singapore_40_stops_v6/) | [v6 dashboard](data/processed/singapore_40_stops_v6/network_od_dashboard.html) |
| v7 | [Candidate 081 export](data/processed/singapore_40_stops_v7/candidate_081/) and [v7 export manifest](data/processed/singapore_40_stops_v7/export_manifest.json) | [Candidate 081 dashboard](data/processed/singapore_40_stops_v7/candidate_081/network_od_dashboard.html) |

Each network has 40 logical nodes, each representing a pair of physical bus stops. Use `stop_mapping.csv` to map LTA stop codes to logical node IDs. Preserve leading zeros when reading LTA stop codes.

- `road_network.csv` stores one row per two-way link, with distances in kilometres and estimated travel times in minutes. `road_network_bidirectional.csv` stores both directions for directed graph loaders.
- `hourly_od/od_00.csv` through `od_23.csv` store 40 × 40 origin–destination matrices. Origin rows are in node-ID order 1–40, and destination column headers are node IDs. Each cell represents average weekday passenger trips during that hour. Preparation keeps trips between different selected nodes, sums their monthly counts by hour, divides by the supplied day count, and rounds the export to two decimal places.
- `network_summary.json`, `hourly_summary.csv`, `node_hourly_demand.csv`, and the audit files record configuration, demand totals, and network construction details.

The [full-network map](visualizations/singapore_full_network_v3.html) shows the citywide route and stop snapshots and uses an online basemap. See also the [selection notes](docs/selection_notes.md).

The [legacy visualizer](scripts/visualize_singapore_network.py) was written for v2, which is absent from this checkout. Use the version-specific scripts below for the supplied networks.

## LTA DataMall sources

| Input in `data/raw/` | DataMall endpoint | Snapshot |
| --- | --- | --- |
| `bus_stops.csv` | `BusStops` (§2.4) | Included. Original download date unrecorded. |
| `bus_routes.csv` | `BusRoutes` (§2.3) | Included. Original download date unrecorded. |
| `origin_destination_bus_202609.csv` | `PV/ODBus` (§2.6) | September 2026. Obtain separately. |

See the [official DataMall datasets page](https://datamall.lta.gov.sg/content/datamall/en/dynamic-data.html) and the archived [API User Guide v6.11, 30 October 2026](docs/LTA_DataMall_API_User_Guide_v6.11.pdf).

## Rebuild or refresh

Run these commands from the repository root. Install the script dependencies in your Python environment.

```sh
python -m pip install pandas numpy networkx scipy requests "plotly>=6.0"
```

Place your archived September origin–destination CSV at `data/raw/origin_destination_bus_202609.csv`, or pass its path with `--od`. The guide describes requesting `PV/ODBus` with `Date=202609` while that month is within DataMall's retrieval window. The API returns a temporary ZIP download link. Extract the CSV and retain a local copy for future rebuilds. Raw OD CSVs are gitignored.

The following commands write to a separate build folder so you can compare the results with the packaged exports. To build another month or day type, pass `--od`, `--month`, `--day-type`, and the matching `--days` value.

```sh
python scripts/prepare_singapore_network_v6.py --days 22 --output builds/v6
python scripts/prepare_singapore_network_v7.py --days 22 --candidate-id 81 --output builds/v7
python scripts/visualize_singapore_v6.py --data builds/v6
python scripts/visualize_singapore_v7.py --data builds/v7
```

Candidate IDs depend on the source data and selection settings. To check candidate 81 against the supplied candidate metrics, add `--reference-metrics data/processed/singapore_40_stops_v6/candidate_metrics.csv` to the v7 command.

To fetch fresh stop and route snapshots, set `LTA_DATAMALL_ACCOUNT_KEY` in your shell environment and run `python scripts/download_lta_data.py --output-dir builds/lta-refresh`. This keeps the original snapshots available for comparison. The downloader does not retrieve monthly OD files.
