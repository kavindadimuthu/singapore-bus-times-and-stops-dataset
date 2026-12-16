"""Download bus stop and route snapshots from LTA DataMall."""

import argparse
import os
from pathlib import Path

import pandas as pd
import requests


BASE_URL = "https://datamall2.mytransport.sg/ltaodataservice"
RAW_DATA_DIR = Path(__file__).resolve().parents[1] / "data" / "raw"


def download_data(endpoint, filename, headers):
    all_records = []
    skip = 0

    while True:
        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            headers=headers,
            params={"$skip": skip},
            timeout=60,
        )
        response.raise_for_status()

        records = response.json()["value"]
        if not records:
            break

        all_records.extend(records)
        print(f"{endpoint}: {len(all_records)} records downloaded")
        skip += len(records)

    pd.DataFrame(all_records).to_csv(filename, index=False)
    print(f"Saved: {filename}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=RAW_DATA_DIR,
        help="Destination for both CSVs. Defaults to the repository's data/raw directory.",
    )
    args = parser.parse_args()

    account_key = os.environ.get("LTA_DATAMALL_ACCOUNT_KEY", "").strip()
    if not account_key:
        parser.error("Set LTA_DATAMALL_ACCOUNT_KEY before downloading data.")

    headers = {"AccountKey": account_key, "accept": "application/json"}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    download_data("BusStops", args.output_dir / "bus_stops.csv", headers)
    download_data("BusRoutes", args.output_dir / "bus_routes.csv", headers)


if __name__ == "__main__":
    main()
