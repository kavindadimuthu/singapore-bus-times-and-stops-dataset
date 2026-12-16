# Singapore LTA 40-Node Bus Network (Peak OD Coverage)

This release explicitly exports candidate 081, which was generated using peak-hour OD breadth. It has more links and a larger share of origin–destination pairs meeting the peak-hour demand threshold than the Daily-Demand Baseline. Candidate IDs depend on the source data and selection settings.

| Property | Value |
| --- | --- |
| Demand period | September 2026, averaged over 22 weekdays |
| Stops | 40 logical nodes formed from 80 physical bus stops |
| Graph | Connected, 50 undirected links (100 directed edges) |
| Average weekday trips within the network | 55,284.95 |
| Peak-hour OD pairs meeting the demand threshold | 44.15% |

The peak-hour percentage is the share of ordered pairs of distinct nodes with at least one average weekday trip in an hour, averaged across the hours starting at 07:00, 08:00, 17:00, and 18:00. The [export manifest](reports/export_manifest.json) identifies the packaged candidate. See the [selection comparison](reports/selection_comparison.json) and the [Daily-Demand Baseline](../daily_demand_baseline/README.md) for the comparison with candidate 004.

## Load the dataset

| File | How to use it |
| --- | --- |
| [`bus_stops.csv`](bus_stops.csv) | One row per logical node, with coordinates and member stop codes. |
| [`stop_mapping.csv`](stop_mapping.csv) | Maps physical LTA `BusStopCode` values to logical `stop_id` values. Read LTA stop codes as strings to preserve leading zeros. |
| [`road_network.csv`](road_network.csv) | One row per undirected link, with distance in kilometres and estimated travel time in minutes. To build a directed graph, add a reverse edge with the same distance and travel time for each row. |
| [`hourly_od/`](hourly_od/) | 24 demand matrices, from `od_00.csv` through `od_23.csv`. |
| [`hourly_summary.csv`](reports/hourly_summary.csv) and [`node_hourly_demand.csv`](reports/node_hourly_demand.csv) | Network-wide and per-node demand totals for each hour. |
| [`network_summary.json`](reports/network_summary.json), [`edge_audit.csv`](reports/edge_audit.csv), and [`selected_stop_pairs.csv`](reports/selected_stop_pairs.csv) | Build settings, links and their supporting route evidence, and the physical stops paired into each node. |

Each OD matrix is 40 × 40. Origin rows are in `stop_id` order from 1 to 40, and destination column headers are the destination IDs. For example, row 3 under column `12` in `od_07.csv` is the estimated average number of passenger trips from node 3 to node 12 between 07:00 and 08:00 on a September weekday. The build divides monthly counts by 22 and rounds to two decimal places. It includes only trips between different nodes in this network. Travel times are estimated using an assumed speed of 20 km/h.

Use the [interactive dashboard](visualizations/network_od_dashboard.html) to inspect the network and the hourly OD matrices.

See [`reports/`](reports/) for selection and validation files.

## Rebuild this export

Use the [shared raw snapshots](../../raw/README.md) and install the dependencies listed in the [root README](../../../README.md#rebuild-or-refresh). The [preparation script](../../../scripts/prepare_peak_od_coverage.py) builds the graph and OD matrices. The [visualization script](../../../scripts/visualize_peak_od_coverage.py) builds the dashboard.

Run these commands from the repository root to write the rebuild to a separate folder. The `--candidate-id 81` argument selects this pack.

```sh
python scripts/prepare_peak_od_coverage.py --month 2026-09 --day-type WEEKDAY --days 22 --candidate-id 81 --output builds/peak_od_coverage
python scripts/visualize_peak_od_coverage.py --data builds/peak_od_coverage
```
