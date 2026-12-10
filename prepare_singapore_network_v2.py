"""Build a strongly connected 40-stop directed subnetwork and integer hourly OD matrices.
Run: python prepare_singapore_network_v2.py --days 22 --month 2026-09
"""
import argparse
from collections import deque
import json
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
from scipy import sparse


def codes(series):
    return series.astype('string').str.strip().str.zfill(5)


def build_graph(stops_file, routes_file):
    stops = pd.read_csv(stops_file, dtype={'BusStopCode': 'string'})
    routes = pd.read_csv(routes_file, dtype={'BusStopCode': 'string', 'ServiceNo': 'string'})
    for df in (stops, routes):
        df['BusStopCode'] = codes(df['BusStopCode'])
    stops = stops.dropna(subset=['BusStopCode']).drop_duplicates('BusStopCode').set_index('BusStopCode')
    routes['StopSequence'] = pd.to_numeric(routes['StopSequence'], errors='raise')
    routes['Distance'] = pd.to_numeric(routes['Distance'], errors='raise')
    graph = nx.DiGraph()
    for _, group in routes.groupby(['ServiceNo', 'Direction'], sort=False):
        rows = list(group.sort_values('StopSequence').itertuples(index=False))
        for a, b in zip(rows, rows[1:]):
            u, v = a.BusStopCode, b.BusStopCode
            if pd.isna(u) or pd.isna(v) or u == v or u not in stops.index or v not in stops.index:
                continue
            if b.StopSequence != a.StopSequence + 1:
                continue
            distance = float(b.Distance - a.Distance)
            if not np.isfinite(distance) or distance < -1e-8:
                continue
            distance = max(0.0, round(distance, 6))
            if not graph.has_edge(u, v) or distance < graph[u][v]['distance_km']:
                graph.add_edge(u, v, distance_km=distance)
    return stops, graph


def demand_chunks(filename, month, day_type, chunksize):
    columns = ['YEAR_MONTH', 'DAY_TYPE', 'TIME_PER_HOUR', 'ORIGIN_PT_CODE', 'DESTINATION_PT_CODE', 'TOTAL_TRIPS']
    for chunk in pd.read_csv(filename, usecols=columns, dtype={'ORIGIN_PT_CODE': 'string', 'DESTINATION_PT_CODE': 'string', 'YEAR_MONTH': 'string'}, chunksize=chunksize):
        chunk = chunk.loc[(chunk['YEAR_MONTH'].str.strip() == month) & (chunk['DAY_TYPE'].str.strip().str.upper() == day_type)].copy()
        chunk['ORIGIN_PT_CODE'] = codes(chunk['ORIGIN_PT_CODE'])
        chunk['DESTINATION_PT_CODE'] = codes(chunk['DESTINATION_PT_CODE'])
        chunk['TOTAL_TRIPS'] = pd.to_numeric(chunk['TOTAL_TRIPS'], errors='raise')
        chunk['TIME_PER_HOUR'] = pd.to_numeric(chunk['TIME_PER_HOUR'], errors='raise')
        if not chunk['TIME_PER_HOUR'].isin(range(24)).all() or not (chunk['TOTAL_TRIPS'] >= 0).all() or not np.isfinite(chunk['TOTAL_TRIPS']).all():
            raise ValueError('Invalid hour or trip count in OD file.')
        yield chunk.loc[chunk['ORIGIN_PT_CODE'] != chunk['DESTINATION_PT_CODE']]


def aggregate_demand(args, index):
    n = len(index)
    demand = sparse.csr_matrix((n, n), dtype=np.float64)
    matched = 0.0
    total = 0.0
    for chunk in demand_chunks(args.od, args.month, args.day_type, args.chunksize):
        total += float(chunk['TOTAL_TRIPS'].sum())
        origin = chunk['ORIGIN_PT_CODE'].map(index)
        dest = chunk['DESTINATION_PT_CODE'].map(index)
        valid = origin.notna() & dest.notna()
        values = chunk.loc[valid, 'TOTAL_TRIPS'].to_numpy(dtype=float)
        matched += float(values.sum())
        batch = sparse.coo_matrix((values, (origin[valid].to_numpy(dtype=int), dest[valid].to_numpy(dtype=int))), shape=(n, n)).tocsr()
        demand = demand + batch
    if matched <= 0:
        raise ValueError('No matching positive demand. Check month, day type and stop IDs.')
    print(f'Matched trips on graph: {matched:,.0f} / {total:,.0f} (excluding same-stop trips)')
    return demand, matched, total


def shortest_links(selected, adjacency, limit):
    """Multi-source BFS: each discovered node links one step toward a selected node."""
    parent = {u: None for u in selected}
    queue = deque((u, 0) for u in sorted(selected))
    while queue:
        u, depth = queue.popleft()
        if depth == limit:
            continue
        for v in adjacency[u]:
            if v not in parent:
                parent[v] = u
                queue.append((v, depth + 1))
    return parent


def choose_network(graph, demand, nodes, index, size, seeds):
    # An induced strongly connected graph must lie within one full-graph SCC.
    components = [c for c in nx.strongly_connected_components(graph) if len(c) >= size]
    eligible = set().union(*components)
    if not eligible:
        raise ValueError(f'No strongly connected component has at least {size} stops.')
    total = np.asarray(demand.sum(axis=0)).ravel() + np.asarray(demand.sum(axis=1)).ravel()
    symmetric = (demand + demand.T).tocsr()
    forward = [tuple(sorted(index[v] for v in graph.successors(u))) for u in nodes]
    reverse = [tuple(sorted(index[v] for v in graph.predecessors(u))) for u in nodes]
    start = sorted((index[u] for u in eligible), key=lambda i: (-total[i], nodes[i]))[:seeds]
    best = None
    seen = set()
    failed = 0
    # Add directed ears: a path leaving the selected graph and returning to it.
    # Every new node is then reachable both from and back to the selected graph.
    for trial, seed in enumerate(start, 1):
        selected = {seed}
        scores = symmetric.getrow(seed).toarray().ravel()
        while len(selected) < size:
            remaining = size - len(selected)
            back_to_selected = shortest_links(selected, reverse, remaining)
            from_selected = shortest_links(selected, forward, remaining)
            outgoing = set(v for u in selected for v in forward[u]) - selected
            incoming = set(v for u in selected for v in reverse[u]) - selected
            ears = set()
            for frontier, links in ((outgoing, back_to_selected), (incoming, from_selected)):
                for v in sorted(frontier):
                    if v not in links:
                        continue
                    path = []
                    while v not in selected:
                        path.append(v)
                        v = links[v]
                    if 0 < len(path) <= remaining:
                        ears.add(tuple(sorted(path)))
            if not ears:
                break
            def rank_ear(ear):
                ids = list(ear)
                # New trips between selected and added stops, plus trips within the ear.
                gain = float(scores[ids].sum()) + float(demand[ids, :][:, ids].sum())
                # Vary the heuristic between seeds to improve search diversity.
                primary = gain / len(ids) if trial % 2 else gain
                return (primary, gain, -len(ids), float(total[ids].sum()), tuple(-i for i in ids))
            ear = max(ears, key=rank_ear)
            selected.update(ear)
            for nxt in ear:
                scores += symmetric.getrow(nxt).toarray().ravel()
        if len(selected) != size:
            failed += 1
        else:
            ids = sorted(selected)
            signature = tuple(ids)
            if signature not in seen:
                seen.add(signature)
                chosen = [nodes[i] for i in ids]
                sub = graph.subgraph(chosen)
                if not nx.is_strongly_connected(sub):
                    raise RuntimeError('Internal error: candidate is not strongly connected.')
                internal = float(demand[ids, :][:, ids].sum())
                if internal > 0 and (best is None or internal > best[1]):
                    best = (chosen, internal, internal, 1.0)
        if trial % 10 == 0 or trial == len(start):
            print(f'Seeds tried: {trial}/{len(start)} | unique valid candidates: {len(seen)}', flush=True)
    if best is None:
        raise ValueError(f'No positive-demand strongly connected {size}-stop candidate found. Try increasing --seeds. The search is heuristic; failure does not prove no such network exists.')
    print(f'Unique strongly connected candidates: {len(seen)}; incomplete seeds: {failed}')
    return best, len(seen)


def integer_hourly_od(avg):
    """Largest remainder rounding, separately for each hour (half-up hourly total)."""
    result = np.floor(avg).astype(np.int64)
    for h in range(avg.shape[0]):
        flat = result[h].ravel()
        raw = avg[h].ravel()
        target = int(np.floor(raw.sum() + 0.5))
        extra = target - int(flat.sum())
        fractions = raw - flat
        # Stable ties use row/column order; never allocate to zero or integer cells.
        order = np.argsort(-fractions, kind='stable')
        positive = order[fractions[order] > 0]
        if not 0 <= extra <= len(positive):
            raise RuntimeError('Invalid rounding remainder.')
        flat[positive[:extra]] += 1
        if int(flat.sum()) != target:
            raise RuntimeError('Integer OD total does not match rounded hourly total.')
    return result


def export(args, stops, graph, chosen, internal, reachable, ratio, candidates, matched, total):
    if len(chosen) != args.size or not nx.is_strongly_connected(graph.subgraph(chosen)):
        raise ValueError('Refusing to export a network that is not strongly connected or has the wrong size.')
    output = Path(args.output)
    folder = output / 'hourly_od'
    folder.mkdir(parents=True, exist_ok=True)
    mapping = {u: i + 1 for i, u in enumerate(chosen)}
    pd.DataFrame({'stop_id': range(1, len(chosen) + 1), 'BusStopCode': chosen}).to_csv(output / 'stop_mapping.csv', index=False)
    selected_stops = stops.loc[chosen].reset_index()
    selected_stops.insert(0, 'stop_id', range(1, len(chosen) + 1))
    selected_stops.to_csv(output / 'bus_stops.csv', index=False)
    sub = graph.subgraph(chosen)
    edges = []
    for u, v, attrs in sub.edges(data=True):
        d = attrs['distance_km']
        edges.append({'from_stop': mapping[u], 'to_stop': mapping[v], 'distance_km': d, 'travel_time_min': round(max(0.1, 60 * d / args.speed), 6)})
    pd.DataFrame(edges).sort_values(['from_stop', 'to_stop']).to_csv(output / 'road_network.csv', index=False)
    cube = np.zeros((24, len(chosen), len(chosen)), dtype=float)
    for chunk in demand_chunks(args.od, args.month, args.day_type, args.chunksize):
        origin = chunk['ORIGIN_PT_CODE'].map(mapping)
        dest = chunk['DESTINATION_PT_CODE'].map(mapping)
        valid = origin.notna() & dest.notna()
        np.add.at(cube, (chunk.loc[valid, 'TIME_PER_HOUR'].to_numpy(dtype=int), origin[valid].to_numpy(dtype=int)-1, dest[valid].to_numpy(dtype=int)-1), chunk.loc[valid, 'TOTAL_TRIPS'].to_numpy(dtype=float))
    if not np.isclose(cube.sum(), internal):
        raise ValueError('Hourly OD totals do not match candidate selection totals.')
    avg = cube / args.days
    integer_od = integer_hourly_od(avg)
    for hour in range(24):
        pd.DataFrame(integer_od[hour], columns=range(1, len(chosen) + 1)).to_csv(folder / f'od_{hour:02d}.csv', index=False)
    raw_hourly = avg.sum(axis=(1, 2))
    rounded_hourly = integer_od.sum(axis=(1, 2))
    pd.DataFrame({'hour': range(24), 'monthly_trips': cube.sum(axis=(1, 2)).astype(np.int64), 'average_daily_trips': raw_hourly, 'integer_od_trips': rounded_hourly, 'rounding_difference': rounded_hourly - raw_hourly}).to_csv(output / 'hourly_summary.csv', index=False, float_format='%.6f')
    summary = {'month': args.month, 'day_type': args.day_type, 'days': args.days, 'stops': len(chosen), 'directed_edges': sub.number_of_edges(), 'weakly_connected': nx.is_weakly_connected(sub), 'strongly_connected': nx.is_strongly_connected(sub), 'candidate_networks': candidates, 'internal_monthly_trips': internal, 'reachable_monthly_trips': reachable, 'demand_weighted_reachability_percent': round(100*ratio, 4), 'average_daily_trips': internal / args.days, 'matched_graph_monthly_trips': matched, 'source_monthly_trips_excluding_diagonal': total, 'assumed_speed_kmh': args.speed, 'minimum_estimated_travel_time_min': 0.1}
    summary.update({'rounding_method': 'largest_remainder_per_hour', 'integer_daily_trips': int(integer_od.sum()), 'daily_rounding_difference': float(integer_od.sum() - avg.sum()), 'positive_od_cells_rounded_to_zero': int(((avg > 0) & (integer_od == 0)).sum()), 'max_absolute_hourly_rounding_difference': float(np.max(np.abs(rounded_hourly - raw_hourly)))})
    (output / 'network_summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    print(json.dumps(summary, indent=2))
    print(f'Files saved in {output.resolve()}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stops', default='bus_stops.csv')
    p.add_argument('--routes', default='bus_routes.csv')
    p.add_argument('--od', default='origin_destination_bus_202609.csv')
    p.add_argument('--month', default='2026-09')
    p.add_argument('--day-type', default='WEEKDAY', type=str.upper)
    p.add_argument('--days', required=True, type=int, help='Number of days included in the monthly day-type aggregate.')
    p.add_argument('--size', default=40, type=int)
    p.add_argument('--seeds', default=100, type=int)
    p.add_argument('--speed', default=20.0, type=float)
    p.add_argument('--chunksize', default=100000, type=int)
    p.add_argument('--output', default='singapore_40_stops_v2')
    args = p.parse_args()
    if args.days <= 0 or args.size < 2 or args.seeds < 1 or args.speed <= 0 or args.chunksize <= 0:
        p.error('Provide positive days, seeds, speed and chunksize; size must be at least 2.')
    stops, graph = build_graph(args.stops, args.routes)
    nodes = sorted(graph.nodes)
    index = {u: i for i, u in enumerate(nodes)}
    print(f'Full graph: {len(nodes)} stops, {graph.number_of_edges()} directed edges')
    demand, matched, total = aggregate_demand(args, index)
    (chosen, internal, reachable, ratio), candidates = choose_network(graph, demand, nodes, index, args.size, args.seeds)
    export(args, stops, graph, chosen, internal, reachable, ratio, candidates, matched, total)


if __name__ == '__main__':
    main()
