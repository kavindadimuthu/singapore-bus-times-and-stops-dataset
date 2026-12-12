"""LTA -> Mandl-style undirected network with paired opposite-side stops.
Run with original LTA BusStops, BusRoutes and monthly OD CSVs.
Requires numpy, pandas, scipy, networkx. See --help for options.
"""
import argparse
import calendar
import json
import math
import re
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
from scipy import sparse
from scipy.spatial import cKDTree


def code(s):
    s = str(s).strip()
    return s.zfill(5) if s.isdigit() and len(s) <= 5 else None


def norm(s):
    return ' '.join(re.findall(r'[a-z0-9]+', str(s).lower()))


def stop_name(s):
    # Remove positional words, but keep numbers and actual place names.
    return ' '.join(w for w in norm(s).split()
                    if w not in {'opp','opposite','bef','before','aft','after','outside','o/s','os'})


def read_network(args):
    stops = pd.read_csv(args.stops, dtype={'BusStopCode': str}, keep_default_na=False)
    routes = pd.read_csv(args.routes, dtype={'BusStopCode': str, 'ServiceNo': str, 'Direction': str}, keep_default_na=False)
    stops['BusStopCode'] = stops.BusStopCode.map(code)
    for c in ['Latitude','Longitude']:
        stops[c] = pd.to_numeric(stops[c], errors='coerce')
    valid = stops.BusStopCode.notna() & stops.Latitude.between(1,2) & stops.Longitude.between(103,105)
    invalid_stops = int((~valid).sum())
    stops = stops.loc[valid].copy()
    if stops.BusStopCode.duplicated().any():
        raise ValueError('Duplicate valid BusStopCode in BusStops; clean duplicates first.')
    stops = stops.set_index('BusStopCode').sort_index()
    if stops.empty:
        raise ValueError('No valid bus stops.')
    routes['BusStopCode'] = routes.BusStopCode.map(code)
    routes['StopSequence'] = pd.to_numeric(routes.StopSequence, errors='coerce')
    routes['Distance'] = pd.to_numeric(routes.Distance, errors='coerce')
    for c in ['ServiceNo','Direction']:
        routes[c] = routes[c].str.strip()
    keys = ['ServiceNo','Direction']
    if 'Operator' in routes.columns:
        keys.insert(0,'Operator')
    invalid = (routes.StopSequence.isna() | (routes.StopSequence < 1) | (routes.StopSequence % 1 != 0) | (routes.ServiceNo == '') | ~routes.Direction.isin(['1','2']))
    invalid_routes = int(invalid.sum())
    routes = routes.loc[~invalid].copy()
    # Conflicting stop sequence data is unsafe to infer a route from.
    dupkeys = keys+['StopSequence']
    if (routes.groupby(dupkeys, dropna=False).BusStopCode.nunique(dropna=False)>1).any():
        raise ValueError('Conflicting bus stops at the same service/direction/sequence.')
    if (routes.groupby(dupkeys, dropna=False).Distance.nunique(dropna=False)>1).any():
        raise ValueError('Conflicting cumulative distance at the same service/direction/sequence.')
    routes = routes.drop_duplicates(dupkeys)
    positions = {}
    # Local equirectangular projection in metres, adequate for proximity in Singapore.
    lon0, lat0 = float(stops.Longitude.mean()), float(stops.Latitude.mean())
    for u,r in stops.iterrows():
        positions[u] = np.array([(r.Longitude-lon0)*111320*math.cos(math.radians(lat0)), (r.Latitude-lat0)*111320])
    contexts = defaultdict(lambda: defaultdict(list))
    edges = defaultdict(list)
    missing_stop_rows = 0
    gaps = 0
    invalid_distances = 0
    for key,group in routes.groupby(keys, sort=False, dropna=False):
        service, direction = tuple(key[:-1]), key[-1]
        rows = list(group.sort_values('StopSequence').itertuples(index=False))
        for i,r in enumerate(rows):
            u = r.BusStopCode
            if u not in positions:
                missing_stop_rows += 1
                continue
            prev = rows[i-1].BusStopCode if i>0 and rows[i-1].StopSequence+1==r.StopSequence and rows[i-1].BusStopCode in positions else None
            nxt = rows[i+1].BusStopCode if i+1<len(rows) and r.StopSequence+1==rows[i+1].StopSequence and rows[i+1].BusStopCode in positions else None
            contexts[u][(service,direction)].append((prev,nxt))
        for a,b in zip(rows,rows[1:]):
            if b.StopSequence!=a.StopSequence+1:
                gaps += 1; continue
            u,v=a.BusStopCode,b.BusStopCode
            if u not in positions or v not in positions or u==v:
                continue
            d=float(b.Distance-a.Distance)
            if not np.isfinite(d) or d < -1e-8:
                invalid_distances += 1; continue
            edges[u,v].append(max(0.,d))
    if not edges:
        raise ValueError('No usable consecutive stop connections.')
    print(f'Original: {len(stops):,} stops, {len(edges):,} directed links',flush=True)
    return stops,positions,contexts,edges,dict(invalid_stop_records=invalid_stops,invalid_route_records=invalid_routes,missing_route_stop_records=missing_stop_rows,sequence_gaps=gaps,invalid_distance_links=invalid_distances)


def match_stops(stops,positions,contexts,args):
    ids=sorted(positions)
    xy=np.stack([positions[u] for u in ids])
    road={u:norm(stops.at[u,'RoadName']) for u in ids}
    names={u:stop_name(stops.at[u,'Description']) for u in ids}
    candidates=[]
    def near(a,b):
        return a is not None and b is not None and np.linalg.norm(positions[a]-positions[b])<=args.context_radius
    for i,j in sorted(cKDTree(xy).query_pairs(args.pair_radius)):
        u,v=ids[i],ids[j]
        if not road[u] or road[u]!=road[v]:
            continue
        # Prevent accidentally collapsing same-direction consecutive stops.
        if any(k in contexts[v] for k in contexts[u]):
            continue
        shared=set()
        best_flanks=0
        for (service,direction), cu in contexts[u].items():
            opposite='2' if direction=='1' else '1'
            cv=contexts[v].get((service,opposite),[])
            if not cv:
                continue
            # Same service, opposite directions, and reverse neighbouring sequence.
            flank=max((int(near(pu,nv))+int(near(nu,pv)) for pu,nu in cu for pv,nv in cv),default=0)
            if flank:
                shared.add(service)
                best_flanks=max(best_flanks,flank)
        similarity=SequenceMatcher(None,names[u],names[v]).ratio() if names[u] and names[v] else 0.
        if not shared or not (best_flanks==2 or (best_flanks>=1 and similarity>=args.name_similarity)):
            continue
        d=float(np.linalg.norm(xy[i]-xy[j]))
        score=best_flanks*3+similarity+min(len(shared),5)*0.2+1-d/args.pair_radius
        candidates.append(dict(stop_a=u,stop_b=v,road_name=stops.at[u,'RoadName'],description_a=stops.at[u,'Description'],description_b=stops.at[v,'Description'],separation_m=round(d,3),reverse_flanks=best_flanks,shared_opposite_services=len(shared),name_similarity=round(similarity,4),score=score))
    # Conservative mutual best match; ambiguous alternatives are left separate.
    options=defaultdict(list)
    for c in candidates:
        options[c['stop_a']].append(c); options[c['stop_b']].append(c)
    best={}
    for u,cs in options.items():
        cs.sort(key=lambda c:(-c['score'],c['separation_m'],c['stop_a'],c['stop_b']))
        if len(cs)==1 or cs[0]['score']-cs[1]['score']>=args.match_margin:
            best[u]=cs[0]
    pairs=[c for c in candidates if best.get(c['stop_a']) is c and best.get(c['stop_b']) is c]
    mapping={u:u for u in ids}
    for c in pairs:
        mapping[c['stop_b']]=c['stop_a']
    print(f'Opposite-side candidate pairs: {len(candidates):,}; accepted disjoint pairs: {len(pairs):,}',flush=True)
    return mapping,pairs,candidates


def reciprocal_graph(mapping, edges):
    directed=defaultdict(list)
    collapsed_edges=0
    for (u,v),ds in edges.items():
        a,b=mapping[u],mapping[v]
        if a==b:
            collapsed_edges+=1; continue
        directed[a,b].extend(ds)
    graph=nx.Graph()
    graph.add_nodes_from(sorted(set(mapping.values())))
    nonreciprocal=0
    for (a,b),ds in sorted(directed.items()):
        if (b,a) not in directed:
            nonreciprocal+=1; continue
        if a>b: continue
        ab=float(np.median(ds)); ba=float(np.median(directed[b,a]))
        graph.add_edge(a,b,distance_km=(ab+ba)/2, distance_ab_km=ab,distance_ba_km=ba,observations_ab=len(ds),observations_ba=len(directed[b,a]))
    print(f'Merged graph: {len(graph):,} nodes; {graph.number_of_edges():,} reciprocal undirected edges; {nonreciprocal:,} one-way links excluded',flush=True)
    return graph,dict(merged_directed_links=len(directed),one_way_links_excluded=nonreciprocal,links_collapsed_within_node=collapsed_edges)


def chunks(args):
    cols=['YEAR_MONTH','DAY_TYPE','TIME_PER_HOUR','ORIGIN_PT_CODE','DESTINATION_PT_CODE','TOTAL_TRIPS']
    for df in pd.read_csv(args.od,usecols=cols,dtype={'YEAR_MONTH':str,'ORIGIN_PT_CODE':str,'DESTINATION_PT_CODE':str},chunksize=args.chunksize):
        df=df.loc[(df.YEAR_MONTH.str.strip()==args.month)&(df.DAY_TYPE.str.strip().str.upper()==args.day_type)].copy()
        if df.empty: continue
        df['TIME_PER_HOUR']=pd.to_numeric(df.TIME_PER_HOUR,errors='raise')
        df['TOTAL_TRIPS']=pd.to_numeric(df.TOTAL_TRIPS,errors='raise')
        if not df.TIME_PER_HOUR.isin(range(24)).all() or not np.isfinite(df.TOTAL_TRIPS).all() or (df.TOTAL_TRIPS<0).any() or (df.TOTAL_TRIPS%1!=0).any():
            raise ValueError('Invalid hour or passenger trip count in OD data.')
        for c in ['ORIGIN_PT_CODE','DESTINATION_PT_CODE']:
            df[c]=df[c].str.strip().str.zfill(5)
        yield df


def aggregate(args,mapping,idx):
    # Sparse aggregated monthly OD, not a dense hourly city-wide tensor.
    lookup={u:idx[v] for u,v in mapping.items()}
    n=len(idx); demand=sparse.csr_matrix((n,n),dtype=np.float64)
    total=matched=diagonal=0.
    for k,df in enumerate(chunks(args),1):
        a=df.ORIGIN_PT_CODE.map(lookup); b=df.DESTINATION_PT_CODE.map(lookup)
        valid=a.notna()&b.notna(); same=valid&(a==b); keep=valid&~same
        values=df.TOTAL_TRIPS
        total+=float(values.sum()); matched+=float(values[valid].sum()); diagonal+=float(values[same].sum())
        batch=sparse.coo_matrix((values[keep].to_numpy(dtype=float),(a[keep].to_numpy(dtype=int),b[keep].to_numpy(dtype=int))),shape=(n,n)).tocsr()
        demand=demand+batch
        if k%20==0: print(f'OD chunks processed: {k}',flush=True)
    if demand.sum()<=0: raise ValueError('No positive matched inter-node OD demand; check input month/day type.')
    return demand,dict(source_monthly_trips=total,matched_monthly_trips=matched,citywide_intra_node_monthly_trips=diagonal,unmatched_monthly_trips=total-matched)


def select_network(graph,demand,nodes,idx,args):
    components=[c for c in nx.connected_components(graph) if len(c)>=args.size]
    if not components:
        raise ValueError(f'No reciprocal component has {args.size} nodes. Inspect pairing thresholds or use a smaller network; no artificial edges added.')
    eligible=set().union(*components)
    total=np.asarray(demand.sum(axis=0)).ravel()+np.asarray(demand.sum(axis=1)).ravel()
    sym=(demand+demand.T).tocsr()
    neighbors=[{idx[v] for v in graph.neighbors(u)} for u in nodes]
    seeds=sorted((idx[u] for u in eligible),key=lambda i:(-total[i],i))[:args.seeds]
    seen=set(); best=None
    for seed in seeds:
        chosen={seed}; frontier=neighbors[seed].copy(); scores=sym.getrow(seed).toarray().ravel()
        while len(chosen)<args.size:
            if not frontier: break
            nxt=max(frontier,key=lambda i:(scores[i],len(neighbors[i]&chosen),total[i],-i))
            chosen.add(nxt); frontier=(frontier|neighbors[nxt])-chosen
            scores+=sym.getrow(nxt).toarray().ravel()
        if len(chosen)!=args.size: continue
        ids=tuple(sorted(chosen))
        if ids in seen: continue
        seen.add(ids); ix=list(ids); selected=[nodes[i] for i in ix]
        sub=graph.subgraph(selected)
        internal=float(demand[ix,:][:,ix].sum())
        # Prefer more alternative links when total demand ties.
        rank=(internal,sub.number_of_edges())
        if best is None or rank>best[0]: best=(rank,selected)
    if best is None or best[0][0]<=0: raise ValueError('No connected candidate with positive internal demand.')
    return best[1],best[0][0],len(seen),max(map(len,components))


def round_cube(raw,decimals):
    factor=10**decimals
    scaled=raw*factor
    units=np.floor(scaled+1e-10).astype(np.int64)
    for h in range(len(raw)):
        flat=units[h].ravel(); exact=scaled[h].ravel()
        missing=int(np.floor(exact.sum()+0.5))-int(flat.sum())
        fractions=exact-flat
        order=np.argsort(-fractions,kind='stable')
        order=order[fractions[order]>1e-10]
        if not 0<=missing<=len(order): raise RuntimeError('Rounding mismatch.')
        flat[order[:missing]]+=1
    return units if decimals==0 else units/factor


def export(args,stops,mapping,pairs,candidates,graph,selected,internal,meta):
    n=len(selected); sub=graph.subgraph(selected)
    if n!=args.size or not nx.is_connected(sub): raise RuntimeError('Invalid final graph.')
    local={u:i+1 for i,u in enumerate(selected)}
    stop_lookup={u:local[v] for u,v in mapping.items() if v in local}
    members=defaultdict(list)
    for u,i in stop_lookup.items(): members[i].append(u)
    cube=np.zeros((24,n,n),dtype=np.float64); intra=np.zeros(24)
    for df in chunks(args):
        a=df.ORIGIN_PT_CODE.map(stop_lookup); b=df.DESTINATION_PT_CODE.map(stop_lookup)
        valid=a.notna()&b.notna(); same=valid&(a==b); keep=valid&~same
        np.add.at(intra,df.loc[same,'TIME_PER_HOUR'].to_numpy(dtype=int),df.loc[same,'TOTAL_TRIPS'].to_numpy(dtype=float))
        np.add.at(cube,(df.loc[keep,'TIME_PER_HOUR'].to_numpy(dtype=int),a[keep].to_numpy(dtype=int)-1,b[keep].to_numpy(dtype=int)-1),df.loc[keep,'TOTAL_TRIPS'].to_numpy(dtype=float))
    if not np.isclose(cube.sum(),internal,rtol=0,atol=1e-5): raise RuntimeError('Selected monthly demand totals mismatch.')
    raw=cube/args.days; rounded=round_cube(raw,args.decimals)
    out=Path(args.output); folder=out/'hourly_od'; folder.mkdir(parents=True,exist_ok=True)
    mapping_rows=[]; stop_rows=[]
    for i in range(1,n+1):
        codes=sorted(members[i]); rows=stops.loc[codes]
        stop_rows.append(dict(stop_id=i,BusStopCode=codes[0],member_stop_codes=';'.join(codes),member_count=len(codes),RoadName=' / '.join(sorted(set(rows.RoadName))),Description=' / '.join(sorted(set(rows.Description))),Latitude=rows.Latitude.mean(),Longitude=rows.Longitude.mean()))
        for u in codes: mapping_rows.append(dict(stop_id=i,BusStopCode=u,Latitude=stops.at[u,'Latitude'],Longitude=stops.at[u,'Longitude'],RoadName=stops.at[u,'RoadName'],Description=stops.at[u,'Description']))
    pd.DataFrame(stop_rows).to_csv(out/'bus_stops.csv',index=False)
    pd.DataFrame(mapping_rows).to_csv(out/'stop_mapping.csv',index=False)
    edge_rows=[]; audit=[]
    for a,b,d in sub.edges(data=True):
        if a>b: a,b=b,a
        i,j=local[a],local[b]
        distance=d['distance_km']; time=max(.1,60*distance/args.speed)
        edge_rows.append(dict(from_stop=i,to_stop=j,distance_km=round(distance,6),travel_time_min=round(time,6)))
        audit.append(dict(from_stop=i,to_stop=j,**d))
    edge_df=pd.DataFrame(edge_rows).sort_values(['from_stop','to_stop'])
    edge_df.to_csv(out/'road_network.csv',index=False)
    reverse=edge_df.rename(columns={'from_stop':'to_stop','to_stop':'from_stop'})[edge_df.columns]
    pd.concat([edge_df,reverse],ignore_index=True).sort_values(['from_stop','to_stop']).to_csv(out/'road_network_bidirectional.csv',index=False)
    pd.DataFrame(audit).to_csv(out/'edge_audit.csv',index=False)
    cols=['stop_a','stop_b','road_name','description_a','description_b','separation_m','reverse_flanks','shared_opposite_services','name_similarity','score']
    selected_pairs=[dict(c,stop_id=stop_lookup[c['stop_a']]) for c in pairs if c['stop_a'] in stop_lookup]
    pd.DataFrame(selected_pairs,columns=['stop_id']+cols).to_csv(out/'selected_stop_pairs.csv',index=False)
    accepted={(c['stop_a'],c['stop_b']) for c in pairs}
    pd.DataFrame([dict(c,accepted=(c['stop_a'],c['stop_b']) in accepted) for c in candidates],columns=cols+['accepted']).to_csv(out/'pairing_audit.csv',index=False)
    for h in range(24):
        pd.DataFrame(rounded[h],columns=range(1,n+1)).to_csv(folder/f'od_{h:02d}.csv',index=False,float_format=f'%.{args.decimals}f')
    totals=raw.sum(axis=(1,2)); output_totals=rounded.sum(axis=(1,2))
    pd.DataFrame(dict(hour=range(24),monthly_trips=cube.sum(axis=(1,2)).astype(np.int64),average_daily_trips=totals,exported_od_trips=output_totals,rounding_difference=output_totals-totals,excluded_intra_node_monthly_trips=intra.astype(np.int64),positive_cells=(rounded>0).sum(axis=(1,2)))).to_csv(out/'hourly_summary.csv',index=False,float_format='%.8f')
    summary=dict(month=args.month,day_type=args.day_type,days=args.days,stops=n,physical_stops=len(stop_lookup),paired_nodes=len(selected_pairs),singleton_nodes=n-len(selected_pairs),undirected_edges=sub.number_of_edges(),directed_edges_if_expanded=2*sub.number_of_edges(),connected=True,graph_reachability_percent=100.0,internal_monthly_trips=internal,average_daily_trips=float(raw.sum()),exported_daily_trips=float(rounded.sum()),excluded_selected_intra_node_monthly_trips=float(intra.sum()),od_decimal_places=args.decimals,positive_od_cells_rounded_to_zero=int(((raw>0)&(rounded==0)).sum()),max_hourly_rounding_error=float(np.max(np.abs(output_totals-totals))),assumed_speed_kmh=args.speed,minimum_estimated_travel_time_min=.1,pair_radius_m=args.pair_radius,context_radius_m=args.context_radius,name_similarity_threshold=args.name_similarity,match_margin=args.match_margin,**meta)
    (out/'network_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary,indent=2)); print('Saved:',out.resolve())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stops',default='bus_stops.csv'); p.add_argument('--routes',default='bus_routes.csv'); p.add_argument('--od',default='origin_destination_bus_202609.csv')
    p.add_argument('--month',default='2026-09'); p.add_argument('--day-type',default='WEEKDAY',type=str.upper); p.add_argument('--days',type=int,required=True,help='Actual count of days included in monthly day-type aggregate')
    p.add_argument('--size',type=int,default=40); p.add_argument('--seeds',type=int,default=100); p.add_argument('--pair-radius',type=float,default=100); p.add_argument('--context-radius',type=float,default=150); p.add_argument('--name-similarity',type=float,default=.65); p.add_argument('--match-margin',type=float,default=.15)
    p.add_argument('--speed',type=float,default=20); p.add_argument('--decimals',type=int,choices=[0,2],default=2); p.add_argument('--chunksize',type=int,default=100000); p.add_argument('--output',default='singapore_40_stops_v3')
    a=p.parse_args()
    try: year,month=map(int,a.month.split('-')); maxdays=calendar.monthrange(year,month)[1]
    except ValueError: p.error('Month must be YYYY-MM')
    if not 1<=a.days<=maxdays or a.size<2 or min(a.seeds,a.pair_radius,a.context_radius,a.speed,a.chunksize)<=0 or not 0<=a.name_similarity<=1 or a.match_margin<0: p.error('Invalid configuration.')
    stops,pos,contexts,edges,stats=read_network(a)
    mapping,pairs,candidates=match_stops(stops,pos,contexts,a)
    graph,edge_stats=reciprocal_graph(mapping,edges)
    nodes=sorted(graph); idx={u:i for i,u in enumerate(nodes)}
    demand,od_stats=aggregate(a,mapping,idx)
    selected,internal,num_candidates,max_component=select_network(graph,demand,nodes,idx,a)
    meta=dict(original_physical_stops=len(stops),original_directed_links=len(edges),citywide_merged_nodes=len(graph),citywide_accepted_pairs=len(pairs),citywide_pair_candidates=len(candidates),citywide_reciprocal_edges=graph.number_of_edges(),largest_reciprocal_component=max_component,candidate_networks=num_candidates,**stats,**edge_stats,**od_stats)
    export(a,stops,mapping,pairs,candidates,graph,selected,internal,meta)


if __name__=='__main__': main()
