# Singapore LTA bus networks

This repository contains Singapore bus stop and route snapshots and two 40-node networks prepared for reinforcement learning. Both packaged networks use September 2026 weekday passenger demand averaged over 22 days.

## Use the prepared networks

| Network | Start here | Dashboard |
| --- | --- | --- |
| Daily-Demand Baseline | [Dataset README](data/processed/daily_demand_baseline/README.md) | [Baseline dashboard](data/processed/daily_demand_baseline/visualizations/network_od_dashboard.html) |
| Peak OD Coverage | [Dataset README](data/processed/peak_od_coverage/README.md) | [Peak coverage dashboard](data/processed/peak_od_coverage/visualizations/network_od_dashboard.html) |

Each network has 40 logical nodes, each representing a pair of physical bus stops. Use `stop_mapping.csv` to map LTA stop codes to logical node IDs. Preserve leading zeros when reading LTA stop codes.

Both packs use the same layout directly inside their dataset folder.

```text
README.md
bus_stops.csv
stop_mapping.csv
road_network.csv
network_summary.json
hourly_od/
reports/
visualizations/
```

- `road_network.csv` stores one row per two-way link, with distances in kilometres and estimated travel times in minutes. For a directed graph, add a reverse edge with the same distance and travel time for each row.
- `hourly_od/od_00.csv` through `od_23.csv` store 40 × 40 origin–destination matrices. Origin rows are in node-ID order 1–40, and destination column headers are node IDs. Each cell represents average weekday passenger trips during that hour. Preparation keeps trips between different selected nodes, sums their monthly counts by hour, divides by the supplied day count, and rounds the export to two decimal places.
- `network_summary.json` records configuration and totals. The `reports/` folders hold demand summaries, route evidence, and candidate selection. Each pack's `visualizations/` folder holds its dashboard.

The [full-network map](visualizations/singapore_full_network_v3.html) shows the citywide route and stop snapshots and uses an online basemap. See also the [selection notes](docs/selection_notes.md).

The [legacy visualizer](scripts/visualize_singapore_network.py) was written for v2, which is absent from this checkout. Use the version-specific scripts below for the supplied networks.

## Source data and scripts

Both prepared networks share the [raw LTA DataMall snapshots](data/raw/README.md). Each pack under `data/processed/` contains its graph, hourly OD matrices, audits, and dashboard. The preparation and visualization scripts live in [`scripts/`](scripts/) and each pack's README links to the scripts used to build it.

## Rebuild or refresh

Run these commands from the repository root. Install the script dependencies in your Python environment.

```sh
python -m pip install pandas numpy networkx scipy requests "plotly>=6.0"
```

Place the [September origin–destination snapshot](data/raw/README.md#restore-the-september-demand-snapshot) at `data/raw/origin_destination_bus_202609.csv`, or pass its path with `--od`.

The following commands write to a separate build folder so you can compare the results with the packaged exports. To build another month or day type, pass `--od`, `--month`, `--day-type`, and the matching `--days` value.

```sh
python scripts/prepare_daily_demand_baseline.py --days 22 --output builds/daily_demand_baseline
python scripts/prepare_peak_od_coverage.py --days 22 --candidate-id 81 --output builds/peak_od_coverage
python scripts/visualize_daily_demand_baseline.py --data builds/daily_demand_baseline
python scripts/visualize_peak_od_coverage.py --data builds/peak_od_coverage
```

Candidate IDs depend on the source data and selection settings. To check candidate 81 against the supplied candidate metrics, add `--reference-metrics data/processed/daily_demand_baseline/reports/candidate_metrics.csv` to the Peak OD Coverage build command.

To fetch fresh stop and route snapshots, set `LTA_DATAMALL_ACCOUNT_KEY` in your shell environment and run `python scripts/download_lta_data.py --output-dir builds/lta-refresh`. This keeps the original snapshots available for comparison. The downloader does not retrieve monthly OD files.
