import requests
import pandas as pd

API_KEY = "jTs+5QTsQUaTSDpNNnOmmA=="

BASE_URL = "https://datamall2.mytransport.sg/ltaodataservice"

HEADERS = {
    "AccountKey": API_KEY,
    "accept": "application/json"
}


def download_data(endpoint, filename):

    all_records = []
    skip = 0

    while True:

        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            headers=HEADERS,
            params={"$skip": skip},
            timeout=60
        )

        response.raise_for_status()

        records = response.json()["value"]

        if not records:
            break

        all_records.extend(records)

        print(
            f"{endpoint}: {len(all_records)} records downloaded"
        )

        skip += len(records)

    df = pd.DataFrame(all_records)

    df.to_csv(filename, index=False)

    print(f"Saved: {filename}")


download_data("BusStops", "bus_stops.csv")

download_data("BusRoutes", "bus_routes.csv")