"""LTA -> Mandl-style graph: exactly two physical stops per logical node.
Match reverse route sequences, then keep only observed two-way route links.
Usage: python scripts/prepare_peak_od_coverage.py --days 22 --candidate-id 81
V6 candidate generation is unchanged. IDs are local to the input data and selection configuration.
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
    stops = pd.read_csv(args.stops, dtype={'BusStopCode': str, 'RoadName': str, 'Description': str}, keep_default_na=False)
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
    edges = defaultdict(list)
    route_rows = {}
    missing_stop_rows = 0
    gaps = 0
    invalid_distances = 0
    for key,group in routes.groupby(keys, sort=False, dropna=False):
        service, direction = tuple(key[:-1]), key[-1]
        rows = list(group.sort_values('StopSequence').itertuples(index=False))
        route_rows[service,direction] = rows
        for i,r in enumerate(rows):
            u = r.BusStopCode
            if u not in positions:
                missing_stop_rows += 1
                continue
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
    return stops,positions,route_rows,edges,dict(invalid_stop_records=invalid_stops,invalid_route_records=invalid_routes,missing_route_stop_records=missing_stop_rows,sequence_gaps=gaps,invalid_distance_links=invalid_distances)


def align_sequences(left, right, pos, road, names, adjacent, args):
    """Maximum-score monotonic alignment; right is direction 2 reversed.
    Skips allow different stop counts and route branches.
    """
    n,m=len(left),len(right)
    dp=np.zeros((n+1,m+1)); back=np.zeros((n+1,m+1),dtype=np.uint8)
    info={}
    def tangent(seq,i):
        u=seq[i]; prev=seq[i-1] if i else u; nxt=seq[i+1] if i+1<len(seq) else u
        d=pos[nxt]-pos[prev]; normd=np.linalg.norm(d)
        return d/normd if normd>5 else None
    lt=[tangent(left,i) for i in range(n)]; rt=[tangent(right,j) for j in range(m)]
    for i,u in enumerate(left):
        for j,v in enumerate(right):
            if u==v:
                info[i,j]=(5.,0.,1.,1.) # same physical stop is an alignment anchor, not a pair
                continue
            d=float(np.linalg.norm(pos[u]-pos[v]))
            if d>args.pair_radius or (u,v) in adjacent or (v,u) in adjacent: continue
            same_road=bool(road[u]) and road[u]==road[v]
            similarity=SequenceMatcher(None,names[u],names[v]).ratio() if names[u] and names[v] else 0.
            if not same_road and similarity<max(.85,args.name_similarity): continue
            heading=float(np.dot(lt[i],rt[j])) if lt[i] is not None and rt[j] is not None else None
            if heading is not None and heading<args.min_heading: continue
            score=2.0+float(same_road)+similarity+(1-d/args.pair_radius)+(.5*max(0,heading) if heading is not None else 0)
            info[i,j]=(score,d,similarity,heading)
    for i in range(1,n+1):
        for j in range(1,m+1):
            best=dp[i-1,j]; move=1
            if dp[i,j-1]>best: best=dp[i,j-1]; move=2
            item=info.get((i-1,j-1))
            if item is not None and dp[i-1,j-1]+item[0]>best:
                best=dp[i-1,j-1]+item[0]; move=3
            dp[i,j]=best; back[i,j]=move
    aligned=[]; i,j=n,m
    while i and j:
        move=back[i,j]
        if move==3:
            aligned.append((i-1,j-1,info[i-1,j-1])); i-=1; j-=1
        elif move==1: i-=1
        else: j-=1
    return aligned[::-1]


def match_stops(stops,pos,route_rows,edges,args):
    road={u:norm(stops.at[u,'RoadName']) for u in pos}
    names={u:stop_name(stops.at[u,'Description']) for u in pos}
    adjacent=set(edges); votes=defaultdict(dict)
    services=sorted({s for s,d in route_rows if (s,'1') in route_rows and (s,'2') in route_rows})
    for service in services:
        left=[r.BusStopCode for r in route_rows[service,'1'] if r.BusStopCode in pos]
        right=[r.BusStopCode for r in reversed(route_rows[service,'2']) if r.BusStopCode in pos]
        aligned=align_sequences(left,right,pos,road,names,adjacent,args)
        for k,(i,j,item) in enumerate(aligned):
            u,v=left[i],right[j]
            if u==v: continue
            # Require a nearby ordered anchor, or a strong name + heading match.
            flanks=0
            for z in (k-1,k+1):
                if 0<=z<len(aligned):
                    x,y,_=aligned[z]
                    if abs(x-i)<=args.alignment_window and abs(y-j)<=args.alignment_window and left[x]!=u and right[y]!=v:
                        flanks+=1
            score,d,similarity,heading=item
            if not flanks and not (similarity>=args.name_similarity and heading is not None and heading>=.7): continue
            key=tuple(sorted((u,v)))
            value=(score+flanks,flanks,d,similarity,heading)
            if service not in votes[key] or value[0]>votes[key][service][0]: votes[key][service]=value
    candidates=[]
    for (u,v),support in sorted(votes.items()):
        best=max(support.values(),key=lambda x:x[0]); score,flanks,d,similarity,heading=best
        candidates.append(dict(stop_a=u,stop_b=v,road_name=stops.at[u,'RoadName'],description_a=stops.at[u,'Description'],description_b=stops.at[v,'Description'],separation_m=round(d,3),reverse_flanks=flanks,shared_opposite_services=len(support),name_similarity=round(similarity,4),score=score+min(len(support),10)*.35,heading_similarity=heading,alignment_services=';'.join('/'.join(k) for k in sorted(support))))
    options=defaultdict(list)
    for c in candidates:
        options[c['stop_a']].append(c); options[c['stop_b']].append(c)
    best={}
    for u,cs in options.items():
        cs.sort(key=lambda c:(-c['score'],c['separation_m'],c['stop_a'],c['stop_b']))
        if len(cs)==1 or cs[0]['score']-cs[1]['score']>=args.match_margin: best[u]=cs[0]
    pairs=[c for c in candidates if best.get(c['stop_a']) is c and best.get(c['stop_b']) is c]
    mapping={u:c['stop_a'] for c in pairs for u in (c['stop_a'],c['stop_b'])}
    print(f'Aligned services: {len(services):,}; candidate pairs: {len(candidates):,}; accepted disjoint pairs: {len(pairs):,}',flush=True)
    return mapping,pairs,candidates


def reciprocal_graph(mapping,route_rows,pos,args):
    """Only observed same-service consecutive runs between paired nodes.
    May contract a bounded number of unpaired intermediate stops, never invent a reverse link.
    """
    obs=defaultdict(list)
    for (service,direction),rows in sorted(route_rows.items()):
        previous=None; path=[]; distance=0.
        for r in rows:
            u=r.BusStopCode
            valid=u in pos and np.isfinite(r.Distance)
            link=valid and previous is not None and r.StopSequence==previous.StopSequence+1 and previous.BusStopCode in pos and np.isfinite(previous.Distance) and r.Distance>=previous.Distance
            if not link: path=[]; distance=0.
            if valid:
                if path and link:
                    path.append(u); distance+=float(r.Distance-previous.Distance)
                if u in mapping:
                    if len(path)>=2 and mapping[path[0]]!=mapping[u] and len(path)-2<=args.max_skipped_stops and distance<=args.max_link_km:
                        a,b=mapping[path[0]],mapping[u]
                        obs[a,b].append((distance,tuple(path),'/'.join(service),direction))
                    path=[u]; distance=0.
                elif len(path)>args.max_skipped_stops+1:
                    path=[]; distance=0.
            previous=r
    graph=nx.Graph(); graph.add_nodes_from(sorted(set(mapping.values())))
    counts={'direct_reciprocal':0,'contracted_reciprocal':0,'excluded':0}
    for a,b in sorted({tuple(sorted((u,v))) for u,v in obs}):
        if (a,b) not in obs or (b,a) not in obs:
            counts['excluded']+=1; continue
        # Prefer direct evidence where available, otherwise shortest observed corridor.
        ab=min(obs[a,b],key=lambda x:(len(x[1]),x[0],x[1],x[2],x[3])); ba=min(obs[b,a],key=lambda x:(len(x[1]),x[0],x[1],x[2],x[3]))
        status='direct_reciprocal' if len(ab[1])==len(ba[1])==2 else 'contracted_reciprocal'
        counts[status]+=1
        graph.add_edge(a,b,distance_km=(ab[0]+ba[0])/2,distance_ab_km=ab[0],distance_ba_km=ba[0],observations_ab=len(obs[a,b]),observations_ba=len(obs[b,a]),edge_status=status,path_ab=';'.join(ab[1]),path_ba=';'.join(ba[1]),service_ab=ab[2],service_ba=ba[2],direction_ab=ab[3],direction_ba=ba[3],skipped_stops_ab=len(ab[1])-2,skipped_stops_ba=len(ba[1])-2)
    sizes=sorted((len(c) for c in nx.connected_components(graph)),reverse=True)
    print(f'Paired-only graph: {len(graph):,} nodes; {graph.number_of_edges():,} reciprocal edges',flush=True)
    print('Edge types:',counts,flush=True); print('Largest components:',sizes[:10],flush=True)
    return graph,dict(merged_directed_links=len(obs),edge_mode='observed_reciprocal_corridors',citywide_direct_reciprocal_edges=counts['direct_reciprocal'],citywide_contracted_reciprocal_edges=counts['contracted_reciprocal'],citywide_assumed_reverse_edges=0,one_way_links_excluded=counts['excluded'],largest_component=sizes[0] if sizes else 0,max_skipped_stops=args.max_skipped_stops,max_link_km=args.max_link_km)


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
    """Chunked sparse monthly demand, plus separate peak-hour matrices."""
    lookup={u:idx[v] for u,v in mapping.items()}
    n=len(idx); shape=(n,n)
    demand=sparse.csr_matrix(shape,dtype=np.float64)
    peak={h:sparse.csr_matrix(shape,dtype=np.float64) for h in args.peak_hours}
    total=matched=diagonal=0.
    for k,df in enumerate(chunks(args),1):
        a=df.ORIGIN_PT_CODE.map(lookup); b=df.DESTINATION_PT_CODE.map(lookup)
        valid=a.notna()&b.notna(); same=valid&(a==b); keep=valid&~same
        values=df.TOTAL_TRIPS
        total+=float(values.sum()); matched+=float(values[valid].sum()); diagonal+=float(values[same].sum())
        def batch(mask):
            return sparse.coo_matrix((values[mask].to_numpy(dtype=float),(a[mask].to_numpy(dtype=int),b[mask].to_numpy(dtype=int))),shape=shape).tocsr()
        demand=demand+batch(keep)
        for h in peak:
            peak[h]=peak[h]+batch(keep&(df.TIME_PER_HOUR==h))
        if k%20==0: print(f'OD chunks processed: {k}',flush=True)
    if demand.sum()<=0: raise ValueError('No positive matched inter-node OD demand; check input month/day type.')
    if sum(x.sum() for x in peak.values())<=0: raise ValueError('No demand in configured peak hours.')
    return demand,peak,dict(source_monthly_trips=total,matched_monthly_trips=matched,citywide_intra_node_monthly_trips=diagonal,unmatched_monthly_trips=total-matched)


def candidate_metrics(ids,demand,peak,args):
    ix=list(ids); n=len(ix)
    daily=demand[ix,:][:,ix].toarray()/args.days
    p=np.stack([m[ix,:][:,ix].toarray()/args.days for m in peak.values()])
    off=~np.eye(n,dtype=bool)
    activity=p.sum(axis=1)+p.sum(axis=2)
    # Each hour is considered separately; q25 measures the lower-demand nodes.
    return dict(daily_trips=float(daily.sum()),peak_mean_hourly_trips=float(p.sum(axis=(1,2)).mean()),
        peak_positive_pair_fraction=float((p[:,off]>0).mean()),
        peak_meaningful_pair_fraction=float((p[:,off]>=args.min_pair_demand).mean()),
        peak_node_activity_q25=float(np.quantile(activity,.25)),
        peak_min_node_activity=float(activity.min()),
        peak_zero_node_hours=int((activity==0).sum()))


def select_network(graph,demand,peak,nodes,idx,args):
    components=[c for c in nx.connected_components(graph) if len(c)>=args.size]
    if not components: raise ValueError(f'No component has {args.size} nodes.')
    eligible=set().union(*components)
    total=np.asarray(demand.sum(axis=0)).ravel()+np.asarray(demand.sum(axis=1)).ravel()
    sym=(demand+demand.T).tocsr()
    peak_sum=sum(peak.values(),sparse.csr_matrix(demand.shape))
    peak_sym=(peak_sum+peak_sum.T).tocsr()
    peak_total=np.asarray(peak_sym.sum(axis=1)).ravel()
    # Count individual peak-hour OD pairs meeting the configurable threshold.
    breadth=sparse.csr_matrix(demand.shape)
    for m in peak.values():
        b=m.copy(); b.data=(b.data>=args.days*args.min_pair_demand).astype(float); b.eliminate_zeros()
        breadth=breadth+b+b.T
    neighbors=[{idx[v] for v in graph.neighbors(u)} for u in nodes]
    eligible_ids=[idx[u] for u in eligible]
    daily_seeds=sorted(eligible_ids,key=lambda i:(-total[i],i))[:args.seeds]
    peak_seeds=sorted(eligible_ids,key=lambda i:(-peak_total[i],i))[:args.seeds]
    seeds=list(dict.fromkeys(daily_seeds+peak_seeds))
    candidates={}; baseline=None
    def grow(seed,mode):
        chosen={seed}; frontier=neighbors[seed].copy()
        ds=sym.getrow(seed).toarray().ravel(); ps=peak_sym.getrow(seed).toarray().ravel(); bs=breadth.getrow(seed).toarray().ravel()
        while len(chosen)<args.size and frontier:
            ix=sorted(frontier)
            if mode=='daily':
                nxt=max(ix,key=lambda i:(ds[i],len(neighbors[i]&chosen),total[i],-i))
            else:
                # Normalize within current frontier; no OD values are modified.
                dmax=max(1.,float(ds[ix].max())); pmax=max(1.,float(ps[ix].max())); bmax=max(1.,float(bs[ix].max()))
                if mode=='peak':
                    nxt=max(ix,key=lambda i:(.25*ds[i]/dmax+.55*ps[i]/pmax+.20*bs[i]/bmax,len(neighbors[i]&chosen),total[i],-i))
                else:
                    nxt=max(ix,key=lambda i:(.20*ds[i]/dmax+.25*ps[i]/pmax+.55*bs[i]/bmax,len(neighbors[i]&chosen),total[i],-i))
            chosen.add(nxt); frontier=(frontier|neighbors[nxt])-chosen
            ds+=sym.getrow(nxt).toarray().ravel(); ps+=peak_sym.getrow(nxt).toarray().ravel(); bs+=breadth.getrow(nxt).toarray().ravel()
        return tuple(sorted(chosen)) if len(chosen)==args.size else None
    def register(ids,mode,seed):
        if ids is None: return None
        if ids not in candidates:
            selected=[nodes[i] for i in ids]; sub=graph.subgraph(selected)
            if not nx.is_connected(sub): raise RuntimeError('Disconnected candidate')
            candidates[ids]=dict(candidate_id=len(candidates)+1,method=mode,seed=nodes[seed],edges=sub.number_of_edges(),**candidate_metrics(ids,demand,peak,args))
        return candidates[ids]
    # Exact V5 greedy baseline using the same daily seed count and tie breaks.
    for seed in daily_seeds:
        ids=grow(seed,'daily'); rec=register(ids,'daily',seed)
        if rec is not None and (baseline is None or (rec['daily_trips'],rec['edges'])>(candidates[baseline]['daily_trips'],candidates[baseline]['edges'])): baseline=ids
    if baseline is None or candidates[baseline]['daily_trips']<=0: raise ValueError('No positive-demand V5-style baseline.')
    for j,seed in enumerate(seeds,1):
        for mode in ('peak','breadth'):
            register(grow(seed,mode),mode,seed)
        if j%25==0 or j==len(seeds): print(f'Balanced seeds: {j}/{len(seeds)}; unique candidates: {len(candidates)}',flush=True)
    maxima={k:max(1e-12,max(r[k] for r in candidates.values())) for k in ('daily_trips','peak_mean_hourly_trips','peak_meaningful_pair_fraction','peak_node_activity_q25')}
    weights=dict(zip(maxima,args.weights)); wsum=sum(weights.values()); weights={k:v/wsum for k,v in weights.items()}
    floor=candidates[baseline]['daily_trips']*args.min_daily_retention
    for ids,r in candidates.items():
        r['score']=sum(weights[k]*r[k]/maxima[k] for k in weights)
        r['eligible']=r['daily_trips']>=floor-1e-8
        r['is_v5_baseline']=ids==baseline
    winner=max((ids for ids,r in candidates.items() if r['eligible']),key=lambda ids:(candidates[ids]['score'],candidates[ids]['daily_trips'],candidates[ids]['edges']))
    # Preserve the V6 automatic winner and registration order. Manual export does
    # not change scores, eligibility, seed ordering or candidate membership.
    for ids,r in candidates.items():
        r['selected']=ids==winner
    by_id={r['candidate_id']:ids for ids,r in candidates.items()}
    requested=list(dict.fromkeys(args.candidate_id or [candidates[winner]['candidate_id']]))
    missing=[i for i in requested if i not in by_id]
    if missing:
        raise ValueError(f'Unknown candidate IDs: {missing}. Available IDs: 1..{len(by_id)}. Use identical V6 inputs and settings.')
    for ids,r in candidates.items():
        r['requested_for_export']=r['candidate_id'] in requested
    table=pd.DataFrame(candidates.values()).sort_values(['selected','score'],ascending=False)
    out = Path(args.output) / 'reports'
    table.to_csv(out/'candidate_metrics.csv',index=False)
    records={str(r['candidate_id']):dict(r,merged_node_codes=[nodes[i] for i in ids]) for ids,r in candidates.items()}
    (out/'candidate_catalog.json').write_text(json.dumps(records,indent=2),encoding='utf-8')
    # The V6 CSV does not store every membership list; verify its identifying metrics.
    reference_verified=False
    if args.reference_metrics:
        ref=pd.read_csv(args.reference_metrics,dtype={'seed':str})
        if ref.candidate_id.duplicated().any(): raise ValueError('Duplicate candidate IDs in reference metrics.')
        ref=ref.set_index('candidate_id')
        for cid in requested:
            if cid not in ref.index: raise ValueError(f'Candidate {cid} missing in reference metrics.')
            old=ref.loc[cid]; new=records[str(cid)]
            for key in ('method','seed'):
                if str(old[key])!=str(new[key]): raise ValueError(f'Candidate {cid} reference mismatch: {key}. Check original files and settings.')
            for key in ('edges','daily_trips','peak_mean_hourly_trips','peak_positive_pair_fraction','peak_meaningful_pair_fraction','peak_node_activity_q25','peak_min_node_activity','peak_zero_node_hours','score'):
                if not np.isclose(float(old[key]),float(new[key]),rtol=1e-9,atol=1e-8):
                    raise ValueError(f'Candidate {cid} reference mismatch: {key} ({old[key]} != {new[key]}). Check original files and settings.')
        reference_verified=True
        print('Requested candidate metrics match the reference V6 CSV.',flush=True)
    common=dict(peak_hours=list(peak),min_meaningful_pair_trips_per_hour=args.min_pair_demand,minimum_daily_retention=args.min_daily_retention,minimum_daily_trips=floor,weights=weights,normalization_maxima=maxima,baseline=records[str(candidates[baseline]['candidate_id'])],automatic_winner=records[str(candidates[winner]['candidate_id'])],reference_metrics_verified=reference_verified)
    exports=[]
    for cid in requested:
        ids=by_id[cid]; rec=records[str(cid)]
        comparison=dict(common,selected=dict(rec),selection_mode='manual_candidate_id' if args.candidate_id else 'automatic_score',exported_candidate_id=cid)
        if not rec['eligible']:
            print(f'WARNING: Candidate {cid} is below the configured daily-demand retention threshold; exporting by explicit request.',flush=True)
        exports.append(([nodes[i] for i in ids],float(demand[list(ids),:][:,list(ids)].sum()),comparison))
    (out/'export_plan.json').write_text(json.dumps(dict(common,requested_candidate_ids=requested),indent=2),encoding='utf-8')
    return exports,len(candidates),max(map(len,components))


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


def export(args,stops,mapping,pairs,graph,selected,internal,meta):
    n=len(selected); sub=graph.subgraph(selected)
    if n!=args.size or not nx.is_connected(sub): raise RuntimeError('Invalid final graph.')
    local={u:i+1 for i,u in enumerate(selected)}
    stop_lookup={u:local[v] for u,v in mapping.items() if v in local}
    members=defaultdict(list)
    for u,i in stop_lookup.items(): members[i].append(u)
    if len(members)!=n or any(len(v)!=2 for v in members.values()): raise RuntimeError('Every selected node must contain exactly two physical stops.')
    cube=np.zeros((24,n,n),dtype=np.float64); intra=np.zeros(24)
    for df in chunks(args):
        a=df.ORIGIN_PT_CODE.map(stop_lookup); b=df.DESTINATION_PT_CODE.map(stop_lookup)
        valid=a.notna()&b.notna(); same=valid&(a==b); keep=valid&~same
        np.add.at(intra,df.loc[same,'TIME_PER_HOUR'].to_numpy(dtype=int),df.loc[same,'TOTAL_TRIPS'].to_numpy(dtype=float))
        np.add.at(cube,(df.loc[keep,'TIME_PER_HOUR'].to_numpy(dtype=int),a[keep].to_numpy(dtype=int)-1,b[keep].to_numpy(dtype=int)-1),df.loc[keep,'TOTAL_TRIPS'].to_numpy(dtype=float))
    if not np.isclose(cube.sum(),internal,rtol=0,atol=1e-5): raise RuntimeError('Selected monthly demand totals mismatch.')
    raw=cube/args.days; rounded=round_cube(raw,args.decimals)
    out=Path(args.output); folder=out/'hourly_od'; folder.mkdir(parents=True,exist_ok=True)
    reports = out / 'reports'
    reports.mkdir(exist_ok=True)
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
        audit.append(dict(from_stop=i,to_stop=j,merged_code_a=a,merged_code_b=b,**d))
    edge_df=pd.DataFrame(edge_rows).sort_values(['from_stop','to_stop'])
    edge_df.to_csv(out/'road_network.csv',index=False)
    pd.DataFrame(audit).to_csv(reports/'edge_audit.csv',index=False)
    cols=['stop_a','stop_b','road_name','description_a','description_b','separation_m','reverse_flanks','shared_opposite_services','name_similarity','score','heading_similarity','alignment_services']
    selected_pairs=[dict(c,stop_id=stop_lookup[c['stop_a']]) for c in pairs if c['stop_a'] in stop_lookup]
    pd.DataFrame(selected_pairs,columns=['stop_id']+cols).to_csv(reports/'selected_stop_pairs.csv',index=False)
    for h in range(24):
        pd.DataFrame(rounded[h],columns=range(1,n+1)).to_csv(folder/f'od_{h:02d}.csv',index=False,float_format=f'%.{args.decimals}f')
    totals=raw.sum(axis=(1,2)); output_totals=rounded.sum(axis=(1,2))
    off=~np.eye(n,dtype=bool)
    pd.DataFrame([dict(hour=h,stop_id=i+1,outgoing=float(rounded[h,i,:].sum()),incoming=float(rounded[h,:,i].sum()),positive_outgoing_pairs=int((rounded[h,i,:]>0).sum()),positive_incoming_pairs=int((rounded[h,:,i]>0).sum())) for h in range(24) for i in range(n)]).to_csv(reports/'node_hourly_demand.csv',index=False,float_format='%.2f')
    pd.DataFrame(dict(hour=range(24),monthly_trips=cube.sum(axis=(1,2)).astype(np.int64),average_daily_trips=totals,exported_od_trips=output_totals,rounding_difference=output_totals-totals,excluded_intra_node_monthly_trips=intra.astype(np.int64),positive_cells=(rounded>0).sum(axis=(1,2)),zero_pair_percent=100*(rounded[:,off]==0).mean(axis=1),meaningful_pair_percent=100*(rounded[:,off]>=args.min_pair_demand).mean(axis=1))).to_csv(reports/'hourly_summary.csv',index=False,float_format='%.8f')
    summary=dict(month=args.month,day_type=args.day_type,days=args.days,stops=n,physical_stops=len(stop_lookup),paired_nodes=len(selected_pairs),singleton_nodes=n-len(selected_pairs),undirected_edges=sub.number_of_edges(),directed_edges_if_expanded=2*sub.number_of_edges(),connected=True,graph_reachability_percent=100.0,internal_monthly_trips=internal,average_daily_trips=float(raw.sum()),exported_daily_trips=float(rounded.sum()),excluded_selected_intra_node_monthly_trips=float(intra.sum()),od_decimal_places=args.decimals,positive_od_cells_rounded_to_zero=int(((raw>0)&(rounded==0)).sum()),max_hourly_rounding_error=float(np.max(np.abs(output_totals-totals))),assumed_speed_kmh=args.speed,minimum_estimated_travel_time_min=.1,pair_radius_m=args.pair_radius,alignment_window=args.alignment_window,min_heading=args.min_heading,name_similarity_threshold=args.name_similarity,match_margin=args.match_margin,**meta)
    summary.update({f'selected_{kind}_edges':sum(d['edge_status']==kind for _,_,d in sub.edges(data=True)) for kind in ('direct_reciprocal','contracted_reciprocal','assumed_reverse')})
    (out/'network_summary.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary,indent=2)); print('Saved:',out.resolve())


def main():
    p=argparse.ArgumentParser(description=__doc__)
    data = Path(__file__).resolve().parents[1] / 'data'
    raw = data / 'raw'
    p.add_argument('--stops', default=raw / 'bus_stops.csv')
    p.add_argument('--routes', default=raw / 'bus_routes.csv')
    p.add_argument('--od', default=raw / 'origin_destination_bus_202609.csv')
    p.add_argument('--month',default='2026-09'); p.add_argument('--day-type',default='WEEKDAY',type=str.upper); p.add_argument('--days',type=int,required=True,help='Actual count of days included in monthly day-type aggregate')
    p.add_argument('--size',type=int,default=40); p.add_argument('--seeds',type=int,default=100); p.add_argument('--pair-radius',type=float,default=150); p.add_argument('--context-radius',type=float,default=150,help=argparse.SUPPRESS); p.add_argument('--name-similarity',type=float,default=.65); p.add_argument('--match-margin',type=float,default=.15)
    p.add_argument('--speed',type=float,default=20); p.add_argument('--decimals',type=int,choices=[0,2],default=2); p.add_argument('--chunksize',type=int,default=100000)
    p.add_argument('--output', default=data / 'processed' / 'peak_od_coverage')
    p.add_argument('--max-skipped-stops',type=int,default=2,help='Maximum unpaired stops contracted per observed directional link; 0 requires consecutive physical stops.')
    p.add_argument('--max-link-km',type=float,default=2.0)
    p.add_argument('--alignment-window',type=int,default=5)
    p.add_argument('--min-heading',type=float,default=.25)
    p.add_argument('--peak-hours',nargs='+',type=int,default=[7,8,17,18],help='Hour labels to consider separately for peak demand')
    p.add_argument('--min-pair-demand',type=float,default=1.,help='Mean passenger trips per hour defining a meaningful OD pair')
    p.add_argument('--min-daily-retention',type=float,default=.8,help='Minimum fraction of V5-style baseline daily trips')
    p.add_argument('--weights',nargs=4,type=float,default=[.40,.15,.30,.15],metavar=('DAILY','PEAK','BREADTH','NODE'),help='Weights for total daily, peak total, peak pair breadth and lower-quartile node activity')
    p.add_argument('--candidate-id', '--candidate-ids', nargs='+', type=int, default=[81], help='Export one or more candidate IDs. Defaults to candidate 81.')
    p.add_argument('--reference-metrics',type=Path,default=None,help='Optional original V6 candidate_metrics.csv to verify requested candidate metrics before export.')
    a=p.parse_args()
    if a.candidate_id and any(i<1 for i in a.candidate_id): p.error('Candidate IDs must be positive.')
    root = Path(a.output)
    single_pack = len(set(a.candidate_id)) == 1
    if single_pack and (root / 'export_manifest.json').is_file():
        p.error('Use a separate output directory for a single dataset pack.')
    if not single_pack and (root / 'network_summary.json').is_file():
        p.error('Use a separate output directory when exporting multiple candidates.')
    a.peak_hours=sorted(set(a.peak_hours))
    if not a.peak_hours or any(h not in range(24) for h in a.peak_hours) or not np.isfinite([a.min_pair_demand,a.min_daily_retention,*a.weights]).all() or a.min_pair_demand<=0 or not 0<=a.min_daily_retention<=1 or min(a.weights)<0 or sum(a.weights)<=0: p.error('Invalid selection parameters.')
    if a.max_skipped_stops<0 or a.max_link_km<=0 or a.alignment_window<1 or not -1<=a.min_heading<=1: p.error('Invalid alignment or corridor configuration.')
    try: year,month=map(int,a.month.split('-')); maxdays=calendar.monthrange(year,month)[1]
    except ValueError: p.error('Month must be YYYY-MM')
    if not 1<=a.days<=maxdays or a.size<2 or min(a.seeds,a.pair_radius,a.context_radius,a.speed,a.chunksize)<=0 or not 0<=a.name_similarity<=1 or a.match_margin<0: p.error('Invalid configuration.')
    stops,pos,route_rows,edges,stats=read_network(a)
    mapping,pairs,candidates=match_stops(stops,pos,route_rows,edges,a)
    graph,edge_stats=reciprocal_graph(mapping,route_rows,pos,a)
    # Save diagnostics even when a 40-node component cannot be found.
    audit = Path(a.output) / 'reports'; audit.mkdir(parents=True,exist_ok=True)
    accepted={(c['stop_a'],c['stop_b']) for c in pairs}
    pd.DataFrame([dict(c,accepted=(c['stop_a'],c['stop_b']) in accepted) for c in candidates]).to_csv(audit/'pairing_audit.csv',index=False)
    pd.DataFrame([dict(node_a=u,node_b=v,**d) for u,v,d in graph.edges(data=True)]).to_csv(audit/'citywide_edge_audit.csv',index=False)
    pd.DataFrame({'component_size':sorted((len(c) for c in nx.connected_components(graph)),reverse=True)}).to_csv(audit/'component_sizes.csv',index=False)
    (audit/'preselection_summary.json').write_text(json.dumps(dict(original_physical_stops=len(stops),accepted_pairs=len(pairs),**edge_stats),indent=2),encoding='utf-8')
    if edge_stats['largest_component']<a.size:
        raise SystemExit(f"No reciprocal paired component of {a.size} nodes; largest is {edge_stats['largest_component']}. Diagnostics saved in {audit}. No OD data read; no artificial links added.")
    nodes=sorted(graph); idx={u:i for i,u in enumerate(nodes)}
    demand,peak,od_stats=aggregate(a,mapping,idx)
    exports,num_candidates,max_component=select_network(graph,demand,peak,nodes,idx,a)
    exported=[]
    for selected,internal,comparison in exports:
        cid=comparison['exported_candidate_id']
        folder = root if single_pack else root / f'candidate_{cid:03d}'
        folder.mkdir(parents=True,exist_ok=True)
        local_args=argparse.Namespace(**vars(a)); local_args.output=str(folder)
        meta=dict(original_physical_stops=len(stops),original_directed_links=len(edges),citywide_merged_nodes=len(graph),citywide_accepted_pairs=len(pairs),citywide_pair_candidates=len(candidates),citywide_undirected_edges=graph.number_of_edges(),candidate_networks=num_candidates,exported_candidate_id=cid,selection_comparison=comparison,**stats,**edge_stats,**od_stats)
        print(f'Exporting candidate {cid} ({comparison["selected"]["daily_trips"]:,.2f} average daily trips)',flush=True)
        export(local_args,stops,mapping,pairs,graph,selected,internal,meta)
        (folder/'reports'/'selection_comparison.json').write_text(json.dumps(comparison,indent=2),encoding='utf-8')
        exported.append(dict(candidate_id=cid,folder=folder.relative_to(root).as_posix(),metrics=comparison['selected']))
    manifest_dir = root / 'reports' if single_pack else root
    (manifest_dir / 'export_manifest.json').write_text(json.dumps(exported,indent=2),encoding='utf-8')
    print('Exported to:', ', '.join(str(root / item['folder']) for item in exported),flush=True)


if __name__=='__main__': main()
