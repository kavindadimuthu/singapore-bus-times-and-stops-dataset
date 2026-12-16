# LTA DataMall source snapshots

These files are the shared inputs for the [v6 Daily-Demand Baseline](../processed/singapore_40_stops_v6/README.md) and [v7 Peak OD Coverage, Candidate 081](../processed/singapore_40_stops_v7/candidate_081/README.md).

| Input | DataMall endpoint | Snapshot |
| --- | --- | --- |
| [`bus_stops.csv`](bus_stops.csv) | `BusStops` (§2.4) | Physical stops and coordinates. Included in Git. Original download date unrecorded. |
| [`bus_routes.csv`](bus_routes.csv) | `BusRoutes` (§2.3) | Stop sequences by service and direction. Included in Git. Original download date unrecorded. |
| `origin_destination_bus_202609.csv` | `PV/ODBus` (§2.6) | September 2026 passenger trip counts by origin, destination, hour, and day type. Stored locally and gitignored. |

See the [archived DataMall API guide](../../docs/LTA_DataMall_API_User_Guide_v6.11.pdf) and the [official DataMall datasets page](https://datamall.lta.gov.sg/content/datamall/en/dynamic-data.html).

## Restore the September demand snapshot

Extract the archived CSV into this folder as `origin_destination_bus_202609.csv`. When the month is within DataMall's retrieval window, request `PV/ODBus` with `Date=202609` and extract the ZIP from the temporary download link. To rebuild using a CSV at a different path, pass `--od <path>` to the preparation script.

The snapshot retrieved on 16 December 2026 contains 5,863,920 data rows and is 239,594,439 bytes. Its SHA-256 is `1b45454a55e04051aa7ad1f678b209c0b4ca96e3f9ce9e38ea96223a5d7c6030`.
