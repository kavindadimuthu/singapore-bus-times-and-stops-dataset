"""Inspect the V7 Mandl-style network and hourly OD matrices in one HTML dashboard.
Usage: python scripts/visualize_peak_od_coverage.py
Install: pip install pandas numpy networkx "plotly>=6.0"
"""
import argparse
import json
from pathlib import Path
import numpy as np
import pandas as pd
import networkx as nx
from plotly.offline import get_plotlyjs
import plotly.graph_objects as go


def read_data(folder):
    stops = pd.read_csv(folder/'bus_stops.csv', dtype={'BusStopCode':str,'member_stop_codes':str}, keep_default_na=False).sort_values('stop_id')
    members = pd.read_csv(folder/'stop_mapping.csv', dtype={'BusStopCode':str}, keep_default_na=False).sort_values(['stop_id','BusStopCode'])
    edges = pd.read_csv(folder/'road_network.csv')
    reports = folder / 'reports'
    if not reports.is_dir():
        reports = folder
    audit = pd.read_csv(reports/'edge_audit.csv', keep_default_na=False)
    pairs = pd.read_csv(reports/'selected_stop_pairs.csv', dtype={'stop_a':str,'stop_b':str}, keep_default_na=False)
    n = len(stops); ids = list(range(1,n+1))
    if n<2 or stops.stop_id.tolist()!=ids: raise ValueError('Expected logical IDs 1..N.')
    if members.BusStopCode.duplicated().any() or members.groupby('stop_id').size().to_dict()!={i:2 for i in ids} or sorted(pairs.stop_id.tolist())!=ids:
        raise ValueError('Expected exactly two unique physical stops and one pair per logical node.')
    for r in stops.itertuples():
        m=members[members.stop_id==r.stop_id]; p=pairs[pairs.stop_id==r.stop_id].iloc[0]
        if set(m.BusStopCode)!=set(r.member_stop_codes.split(';')) or set(m.BusStopCode)!={p.stop_a,p.stop_b}:
            raise ValueError(f'Stop mapping mismatch at node {r.stop_id}.')
        if not np.allclose(m[['Latitude','Longitude']].mean(), [r.Latitude,r.Longitude],rtol=0,atol=1e-7):
            raise ValueError(f'Logical coordinate mismatch at node {r.stop_id}.')
    for frame in (stops,members):
        if not frame.Latitude.between(1,2).all() or not frame.Longitude.between(103,105).all(): raise ValueError('Invalid Singapore coordinates.')
    def key(a,b): return tuple(sorted((int(a),int(b))))
    aud={key(r.from_stop,r.to_stop):r._asdict() for r in audit.itertuples(index=False)}
    graph=nx.Graph();graph.add_nodes_from(ids); edge_records=[]
    for r in edges.itertuples(index=False):
        u,v=int(r.from_stop),int(r.to_stop); k=key(u,v)
        if u not in ids or v not in ids or u==v or graph.has_edge(u,v) or k not in aud: raise ValueError('Invalid or duplicated edge.')
        if not np.isfinite([r.distance_km,r.travel_time_min]).all() or r.distance_km<0 or r.travel_time_min<=0: raise ValueError('Invalid edge weights.')
        a=aud[k]; status=a['edge_status']
        if status not in ('direct_reciprocal','contracted_reciprocal'): raise ValueError('Expected observed reciprocal edge types.')
        graph.add_edge(u,v)
        edge_records.append(dict(u=u,v=v,distance=float(r.distance_km),time=float(r.travel_time_min),status=status,path_ab=str(a['path_ab']),path_ba=str(a['path_ba']),service_ab=str(a['service_ab']),service_ba=str(a['service_ba'])))
    if len(aud)!=len(edge_records) or not nx.is_connected(graph): raise ValueError('Audit or connectivity mismatch.')
    cube=[]
    for h in range(24):
        df=pd.read_csv(folder/'hourly_od'/f'od_{h:02d}.csv')
        if df.shape!=(n,n) or list(df.columns)!=list(map(str,ids)): raise ValueError(f'OD shape/order error at {h:02d}:00.')
        mat=df.to_numpy(dtype=float)
        if not np.isfinite(mat).all() or (mat<0).any() or np.diag(mat).any(): raise ValueError(f'Invalid OD values at {h:02d}:00.')
        cube.append(mat)
    cube=np.stack(cube)
    summary=pd.read_csv(reports/'hourly_summary.csv').sort_values('hour')
    if summary.hour.tolist()!=list(range(24)) or not np.allclose(summary.exported_od_trips,cube.sum(axis=(1,2)),rtol=0,atol=1e-5): raise ValueError('Hourly OD totals mismatch.')
    summary_path = reports / 'network_summary.json'
    if not summary_path.is_file():
        summary_path = folder / 'network_summary.json'
    meta=json.loads(summary_path.read_text(encoding='utf-8'))
    if meta['stops']!=n or meta['physical_stops']!=len(members) or meta['undirected_edges']!=len(edges) or not np.isclose(meta['exported_daily_trips'],cube.sum(),rtol=0,atol=1e-5): raise ValueError('Network summary mismatch.')
    layout=nx.spring_layout(graph,seed=42)
    return dict(topology={str(i):[float(x) for x in layout[i]] for i in ids},nodes=[dict(id=int(r.stop_id),lat=float(r.Latitude),lon=float(r.Longitude),codes=r.member_stop_codes,name=r.Description,road=r.RoadName,separation=float(pairs.loc[pairs.stop_id==r.stop_id,'separation_m'].iloc[0])) for r in stops.itertuples()],physical=[dict(id=int(r.stop_id),code=r.BusStopCode,lat=float(r.Latitude),lon=float(r.Longitude),name=r.Description) for r in members.itertuples()],edges=edge_records,od=cube.tolist(),meta=meta)


HTML=r'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Singapore Peak OD Coverage | Network and OD explorer</title><style>
*{box-sizing:border-box}body{margin:0;background:#f1f5f9;color:#172b3e;font:14px system-ui,sans-serif}header{padding:24px;background:#17374a;color:white}h1{font-size:25px;margin:0 0 5px}h2{font-size:19px;margin:0 0 8px}main{max-width:1450px;margin:auto;padding:18px}.panel{background:white;border:1px solid #dbe4eb;border-radius:12px;padding:16px;margin-bottom:16px}.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}.stat{padding:12px;border:1px solid #dce5ec;border-radius:8px}.stat b{font-size:23px;display:block}label{display:flex;gap:5px;flex-direction:column;font-weight:600}select,button{font:inherit;padding:8px;border:1px solid #b4c4d0;border-radius:6px;background:white;color:#172b3e}button{cursor:pointer}button:hover{background:#e9f2f9}.controls{display:flex;flex-wrap:wrap;align-items:end;gap:12px}.check{flex-direction:row;align-items:center;font-weight:400;padding:8px 0}.plots{display:grid;grid-template-columns:1.1fr 1fr;gap:16px}.plot{height:610px;width:100%}p,.note{color:#526879;line-height:1.5;margin:6px 0 12px}header p{color:#d4e4ef;margin:0}table{border-collapse:collapse;width:100%}th,td{padding:9px;text-align:left;border-bottom:1px solid #e4ebf1}th{background:#f4f7fa}td:last-child,th:last-child{text-align:right}tbody tr{cursor:pointer}tbody tr:hover{background:#edf5ff}.scroll{max-height:330px;overflow:auto}#status{font-weight:600;color:#274961}.error{color:#b42318}@media(max-width:1000px){.plots{grid-template-columns:1fr}.plot{height:570px}}
</style></head><body><header><h1>Singapore Peak OD Coverage — Network & OD Explorer</h1><p id="subtitle"></p></header><main>
<section class="panel stats" id="stats"></section>
<section class="panel"><h2>Explore demand</h2><div class="controls"><label>Demand period<select id="hour"></select></label><label>Origin<select id="origin"></select></label><label>Destination<select id="dest"></select></label><label>OD links on map<select id="top"><option>0</option><option>5</option><option selected>10</option><option>20</option><option>50</option></select></label><label>Network view<select id="view"><option value="offline">Geographic (offline)</option><option value="map">Street map (online)</option><option value="topology">Mandl-style graph (schematic)</option></select></label><label class="check"><input id="physical" type="checkbox" checked> Physical stop pairs</label><label class="check"><input id="weights" type="checkbox" checked> Edge distance and time labels</label><button id="reset">Reset OD filter</button></div><p id="status"></p><p class="note">Choose an hour, origin and/or destination. Click a heatmap cell or a row in the OD table to isolate one directed pair. Blue OD arrows are demand, not bus paths. The street basemap needs internet; use the offline view if tiles fail.</p></section>
<div class="plots"><section class="panel"><h2>1 · Network and OD flows</h2><p>Green: direct reciprocal edges · orange: contracted reciprocal edges · purple: logical nodes · grey: physical stop pairs · blue: selected OD demand.</p><div class="plot" id="network"></div><p>All line segments are schematic connections using real stop coordinates, not exact road geometry. Click or hover stops/edges for details.</p></section><section class="panel"><h2>2 · Hourly OD heatmap</h2><p>Rows = origin; columns = destination. Hourly views share a fixed colour scale. Daily total has its own scale.</p><div class="plot" id="heatmap"></div><p>Zero = no exported average demand for that pair and period. Demand need not be symmetric.</p></section></div>
<section class="panel"><h2>3 · Highest-demand OD pairs</h2><p>Top 100 positive pairs matching the current filters; click a row to focus on it.</p><div class="scroll"><table><thead><tr><th>Origin</th><th>Destination</th><th>Average passenger trips</th></tr></thead><tbody id="pairs"></tbody></table></div></section>
<section class="panel"><h2>4 · Hourly demand and zero OD pairs</h2><div id="hourly" style="height:460px"></div></section>
<section class="panel"><h2>5 · Passenger demand by node (selected period)</h2><div id="nodeDemand" style="height:380px"></div></section>
<section class="panel"><h2>6 · Network edge weights</h2><p id="speed"></p><div class="scroll"><table><thead><tr><th>From</th><th>To</th><th>Type</th><th>Distance (km)</th><th>Estimated travel time (min)</th></tr></thead><tbody id="edgeTable"></tbody></table></div></section>
<section class="panel"><h2>7 · V5-style baseline vs exported candidate</h2><div id="comparison"></div></section>
</main><script id="data" type="application/json">__DATA__</script><script>__PLOTLY__</script><script>
const d=JSON.parse(document.getElementById('data').textContent), $=x=>document.getElementById(x), N=d.nodes.length, ids=d.nodes.map(n=>n.id), nodes=new Map(d.nodes.map(n=>[n.id,n]));
const fmt=x=>Number(x).toLocaleString('en-US',{maximumFractionDigits:2}), sum=a=>a.reduce((s,v)=>s+v,0), total=m=>sum(m.map(sum)), daily=ids.map((_,i)=>ids.map((_,j)=>sum(d.od.map(m=>m[i][j])))), totals=d.od.map(total), peak=totals.indexOf(Math.max(...totals)), offdiag=N*(N-1), zero=m=>100*m.flatMap((r,i)=>r.filter((_,j)=>i!==j)).filter(v=>v===0).length/offdiag;
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const config={responsive:true,displaylogo:false,scrollZoom:true};const base={paper_bgcolor:'#fff',plot_bgcolor:'#fff',font:{family:'Arial',size:12,color:'#243b53'},margin:{l:50,r:20,t:25,b:50}};
function opt(el,v,t){const o=document.createElement('option');o.value=v;o.textContent=t;el.appendChild(o)}
for(let h=0;h<24;h++)opt($('hour'),h,String(h).padStart(2,'0')+':00');opt($('hour'),'daily','Daily total');$('hour').value=peak;
for(const k of ['origin','dest']){opt($(k),'','All nodes');for(const n of d.nodes)opt($(k),n.id,`${n.id} · ${n.codes}`)}
$('subtitle').textContent=`Candidate ${d.meta.exported_candidate_id ?? 'unknown'} · ${d.meta.month} · ${d.meta.day_type} · Average across ${d.meta.days} days`;
for(const [l,v] of [['Logical nodes',N],['Physical stops',d.physical.length],['Bidirectional edges',d.edges.length],['Daily trips',fmt(total(daily))],['Peak hour',String(peak).padStart(2,'0')+':00']]){let x=document.createElement('div');x.className='stat';let b=document.createElement('b');b.textContent=v;x.append(b,document.createTextNode(l));$('stats').appendChild(x)}
const lon=d.nodes.map(n=>n.lon),lat=d.nodes.map(n=>n.lat), span=Math.max(Math.max(...lon)-Math.min(...lon),Math.max(...lat)-Math.min(...lat),.002), center={lon:(Math.max(...lon)+Math.min(...lon))/2,lat:(Math.max(...lat)+Math.min(...lat))/2};
function matrix(){return $('hour').value==='daily'?daily:d.od[Number($('hour').value)]}
function pairList(m){let p=[];const o=Number($('origin').value),t=Number($('dest').value);for(let i=0;i<N;i++)for(let j=0;j<N;j++)if(i!==j&&m[i][j]>0&&(!o||o===i+1)&&(!t||t===j+1))p.push({u:i+1,v:j+1,q:m[i][j]});return p.sort((a,b)=>b.q-a.q||a.u-b.u||a.v-b.v)}
function choose(u,v){$('origin').value=u;$('dest').value=v;render()}
function geographic(m,flows){const map=$('view').value==='map', topo=$('view').value==='topology', traces=[], annotations=[];const pos=n=>topo?{lon:d.topology[n.id][0],lat:d.topology[n.id][1]}:n;const plotLon=d.nodes.map(n=>pos(n).lon),plotLat=d.nodes.map(n=>pos(n).lat);const plotSpan=topo?2:span;const coords=(x,y)=>map?{type:'scattermap',lon:x,lat:y}:{type:'scatter',x,y};
function line(x,y,c,w,name,hover,legend=false){traces.push({...coords(x,y),mode:'lines',line:{color:c,width:w},name,showlegend:legend,hoverinfo:hover?'text':'skip',text:hover||undefined})}
for(const [kind,color,label] of [['direct_reciprocal','#16836c','Direct reciprocal'],['contracted_reciprocal','#e99528','Contracted reciprocal']]){let first=true;for(const e of d.edges.filter(e=>e.status===kind)){const u=pos(nodes.get(e.u)),v=pos(nodes.get(e.v));line([u.lon,v.lon],[u.lat,v.lat],color,3,label,`${e.u} ↔ ${e.v}<br>${label}<br>${fmt(e.distance)} km · ${fmt(e.time)} min (estimated)<br>Forward: ${esc(e.path_ab)} · ${esc(e.service_ab)}<br>Return: ${esc(e.path_ba)} · ${esc(e.service_ba)}`,first);first=false}}
if($('weights').checked){const xs=[],ys=[],labels=[];for(const e of d.edges){const u=pos(nodes.get(e.u)),v=pos(nodes.get(e.v));xs.push((u.lon+v.lon)/2);ys.push((u.lat+v.lat)/2);labels.push(`${fmt(e.distance)} km / ${fmt(e.time)} min`)}traces.push({...coords(xs,ys),mode:'text',text:labels,textposition:'middle center',textfont:{size:10,color:'#243b53'},hoverinfo:'skip',showlegend:false});}
if(!topo&&$('physical').checked){let x=[],y=[];for(const p of d.physical){const n=nodes.get(p.id);x.push(p.lon,n.lon,null);y.push(p.lat,n.lat,null)}line(x,y,'#8d99a6',1.5,'Physical pairing',null,true);traces.push({...coords(d.physical.map(p=>p.lon),d.physical.map(p=>p.lat)),mode:'markers',marker:{size:6,color:'#8d99a6'},name:'Physical stops',text:d.physical.map(p=>`Node ${p.id}<br>${esc(p.code)} · ${esc(p.name)}`),hovertemplate:'%{text}<extra></extra>'})}
const max=flows[0]?.q||1;let first=true;for(const p of flows){const a=pos(nodes.get(p.u)),b=pos(nodes.get(p.v)),dx=b.lon-a.lon,dy=b.lat-a.lat;const xs=[],ys=[];for(let k=0;k<=20;k++){const t=k/20;xs.push(a.lon+dx*t-dy*.18*4*t*(1-t));ys.push(a.lat+dy*t+dx*.18*4*t*(1-t))}const w=1.5+5*Math.sqrt(p.q/max);line(xs,ys,'rgba(30,99,211,0.68)',w,'OD demand',`${p.u} → ${p.v}<br>${fmt(p.q)} passenger trips`,first);first=false;
// Arrowheads on both geographic views, drawn from the local tangent of the curve.
const k=15,ax=xs[k],ay=ys[k],vx=xs[k]-xs[k-1],vy=ys[k]-ys[k-1],norm=Math.hypot(vx,vy)||1,s=Math.min(plotSpan*.012,Math.hypot(dx,dy)*.15),ux=vx/norm,uy=vy/norm;line([ax-s*ux+s*.55*uy,ax,ax-s*ux-s*.55*uy],[ay-s*uy-s*.55*ux,ay,ay-s*uy+s*.55*ux],'#1e63d3',Math.max(2,w*.7),'OD arrow',`${p.u} → ${p.v}<br>${fmt(p.q)} trips`)}
const activity=ids.map((_,i)=>sum(m[i])+sum(m.map(r=>r[i]))), cap=Math.max(1,...activity);traces.push({...coords(plotLon,plotLat),mode:'markers+text',text:ids.map(String),textposition:'top center',marker:{size:activity.map(q=>10+15*Math.sqrt(q/cap)),color:'#7654a6',opacity:.92},customdata:d.nodes.map((n,i)=>[esc(n.codes),esc(n.name),esc(n.road),n.separation,sum(m[i]),sum(m.map(r=>r[i]))]),name:'Logical nodes',hovertemplate:'Node %{text}<br>Stops: %{customdata[0]}<br>%{customdata[1]}<br>%{customdata[2]}<br>Separation: %{customdata[3]:.1f} m<br>Outgoing: %{customdata[4]:.2f}<br>Incoming: %{customdata[5]:.2f}<extra></extra>'});
const layout={...base,margin:{l:map?0:65,r:15,t:15,b:map?0:60},legend:{orientation:'h',y:1.05},uirevision:$('view').value};if(map)layout.map={style:'carto-positron',center,zoom:Math.max(8,Math.min(16,Math.log2(360/span)-1.3))};else if(topo){layout.xaxis={visible:false,constrain:'domain'};layout.yaxis={visible:false,scaleanchor:'x',scaleratio:1}}else{layout.xaxis={title:'Longitude',constrain:'domain',tickformat:'.3f'};layout.yaxis={title:'Latitude',scaleanchor:'x',scaleratio:1/Math.cos(center.lat*Math.PI/180),tickformat:'.3f'}}return [traces,layout]}
const maxHour=Math.max(1,...d.od.map(m=>Math.max(...m.flat())));let heatReady=false;let renderSerial=0;
async function render(){const serial=++renderSerial,m=matrix(),p=pairList(m),flows=p.slice(0,Number($('top').value));$('status').textContent=`Total demand: ${fmt(total(m))} · Zero OD pairs: ${zero(m).toFixed(1)}% · Matching positive pairs: ${p.length} · Matching trips: ${fmt(sum(p.map(r=>r.q)))} · Displayed flows: ${flows.length}`;
$('pairs').replaceChildren();for(const r of p.slice(0,100)){const tr=document.createElement('tr');for(const text of [r.u,r.v,fmt(r.q)]){const td=document.createElement('td');td.textContent=text;tr.append(td)}tr.onclick=()=>choose(r.u,r.v);$('pairs').append(tr)}
if(!p.length){let tr=document.createElement('tr'),td=document.createElement('td');td.colSpan=3;td.textContent='No positive OD pairs for this selection.';tr.append(td);$('pairs').append(tr)}
const [traces,layout]=geographic(m,flows);try{await Plotly.react('network',traces,layout,config)}catch(e){console.error(e);if(serial===renderSerial){if($('view').value==='map'){$('view').value='offline';return render()}$('status').textContent+=' · Network rendering failed: '+e.message}}
if(serial!==renderSerial)return;
const o=Number($('origin').value),t=Number($('dest').value),shapes=[];if(o)shapes.push({type:'rect',x0:.5,x1:N+.5,y0:o-.5,y1:o+.5,line:{color:'#f59e0b',width:2},fillcolor:'rgba(0,0,0,0)'});if(t)shapes.push({type:'rect',x0:t-.5,x1:t+.5,y0:.5,y1:N+.5,line:{color:'#f59e0b',width:2},fillcolor:'rgba(0,0,0,0)'});
await Plotly.react('nodeDemand',[{type:'bar',x:ids,y:m.map(sum),name:'Outgoing',marker:{color:'#287aa9'}},{type:'bar',x:ids,y:ids.map((_,j)=>sum(m.map(r=>r[j]))),name:'Incoming',marker:{color:'#7654a6'}}],{...base,barmode:'group',xaxis:{title:'Logical node',dtick:1},yaxis:{title:'Passenger trips'},legend:{orientation:'h',y:1.15}},config);
await Plotly.react('heatmap',[{type:'heatmap',z:m,x:ids,y:ids,zmin:0,zmax:$('hour').value==='daily'?Math.max(1,...daily.flat()):maxHour,colorscale:[[0,'#f7f9fb'],[.000001,'#d6e8fa'],[.2,'#80b7e8'],[1,'#08366e']],colorbar:{title:'Trips'},hovertemplate:'Origin %{y} → Destination %{x}<br>Trips: %{z:.2f}<extra></extra>'}],{...base,margin:{l:60,r:50,t:15,b:65},xaxis:{title:'Destination node',dtick:Math.max(1,Math.ceil(N/20)),tickangle:-90},yaxis:{title:'Origin node',autorange:'reversed',dtick:Math.max(1,Math.ceil(N/20)),scaleanchor:'x',scaleratio:1},shapes,uirevision:'heat'},config);
if(!heatReady){$('heatmap').on('plotly_click',e=>{let p=e.points[0];choose(p.y,p.x)});heatReady=true}}
for(const k of ['hour','origin','dest','top','view','physical','weights'])$(k).onchange=()=>render();$('reset').onclick=()=>{$('origin').value='';$('dest').value='';render()};
const hrs=d.od.map((_,i)=>String(i).padStart(2,'0')+':00');Plotly.newPlot('hourly',[{type:'bar',x:hrs,y:totals,name:'Demand',marker:{color:'#287aa9'},hovertemplate:'%{x}<br>%{y:.2f} trips<extra></extra>'},{type:'scatter',x:hrs,y:d.od.map(zero),name:'Zero OD pairs (%)',yaxis:'y2',mode:'lines+markers',line:{color:'#a05d3b'},hovertemplate:'%{x}<br>%{y:.1f}% zero<extra></extra>'}],{...base,margin:{l:70,r:65,t:30,b:70},xaxis:{tickangle:-45},yaxis:{title:'Passenger trips'},yaxis2:{title:'Zero OD pairs (%)',overlaying:'y',side:'right',range:[0,100]},legend:{orientation:'h',y:1.15}},config).then(g=>g.on('plotly_click',e=>{const h=hrs.indexOf(e.points[0].x);if(h>=0){$('hour').value=h;render()}}));
$('speed').textContent=`Assumed average speed: ${d.meta.assumed_speed_kmh} km/h. Distance is the mean of observed forward and return corridor distances. Estimated time uses distance / speed × 60, with a 0.1-minute minimum.`;
for(const e of d.edges){const tr=document.createElement('tr');for(const val of [e.u,e.v,e.status,fmt(e.distance),fmt(e.time)]){const td=document.createElement('td');td.textContent=val;tr.append(td)}$('edgeTable').append(tr)}
const comparison=d.meta.selection_comparison;
if(comparison){const table=document.createElement('table');const rows=[['Metric','V5-style baseline','Exported candidate '+comparison.exported_candidate_id],['Daily trips',fmt(comparison.baseline.daily_trips),fmt(comparison.selected.daily_trips)],['Peak mean hourly trips',fmt(comparison.baseline.peak_mean_hourly_trips),fmt(comparison.selected.peak_mean_hourly_trips)],['Peak positive OD pairs (%)',fmt(100*comparison.baseline.peak_positive_pair_fraction),fmt(100*comparison.selected.peak_positive_pair_fraction)],['Peak meaningful OD pairs (%)',fmt(100*comparison.baseline.peak_meaningful_pair_fraction),fmt(100*comparison.selected.peak_meaningful_pair_fraction)],['Peak node activity Q25',fmt(comparison.baseline.peak_node_activity_q25),fmt(comparison.selected.peak_node_activity_q25)],['Peak minimum node activity',fmt(comparison.baseline.peak_min_node_activity),fmt(comparison.selected.peak_min_node_activity)],['Selection score',comparison.baseline.score.toFixed(4),comparison.selected.score.toFixed(4)]];for(const [i,row] of rows.entries()){const tr=document.createElement('tr');for(const val of row){const td=document.createElement(i===0?'th':'td');td.textContent=val;tr.append(td)}table.append(tr)}$('comparison').append(table);const p=document.createElement('p');p.textContent=`Peak hour labels: ${comparison.peak_hours.join(', ')}. Meaningful OD pair threshold: ${comparison.min_meaningful_pair_trips_per_hour} average trips per hour. Metrics computed before export rounding. Selection: ${comparison.selection_mode || 'unknown'}. Automatic V6 winner: ${comparison.automatic_winner?.candidate_id ?? 'unknown'}. Retention threshold met: ${comparison.selected.eligible ? 'yes' : 'no'}. Reference metrics verified: ${comparison.reference_metrics_verified ? 'yes' : 'no'}.`;$('comparison').append(p)}else{$('comparison').textContent='No V7 selection comparison in this dataset.'}

render();
</script></body></html>'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    processed = Path(__file__).resolve().parents[1] / 'data' / 'processed'
    p.add_argument('--data', type=Path, default=processed / 'peak_od_coverage')
    p.add_argument('--output',type=Path,default=None,help='Custom HTML filename (single candidate only).')
    p.add_argument('--candidate-id','--candidate-ids',nargs='+',type=int,default=None,help='Candidate IDs to visualize; omit to render all exported candidates.')
    a=p.parse_args()
    if not hasattr(go,'Scattermap'): p.error('Install Plotly >= 6.0 for optional street map support.')
    if (a.data/'road_network.csv').is_file():
        if a.candidate_id: p.error('For a single candidate directory, omit --candidate-id.')
        folders=[a.data]
    else:
        if a.candidate_id:
            folders=[a.data/f'candidate_{cid:03d}' for cid in dict.fromkeys(a.candidate_id)]
        else:
            manifest=a.data/'export_manifest.json'
            if not manifest.is_file(): p.error(f'No export manifest in {a.data}; run the V7 preprocessing script first.')
            folders=[a.data/f'candidate_{int(x["candidate_id"]):03d}' for x in json.loads(manifest.read_text(encoding='utf-8'))]
    if not folders: p.error('No candidate folders found.')
    if a.output and len(folders)!=1: p.error('--output requires exactly one candidate.')
    for folder in folders:
        data=read_data(folder)
        encoded=json.dumps(data,ensure_ascii=True,allow_nan=False,separators=(',',':')).replace('<','\\u003c')
        output=a.output or folder/'visualizations'/'network_od_dashboard.html'
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(HTML.replace('__DATA__',encoded).replace('__PLOTLY__',get_plotlyjs()),encoding='utf-8')
        print(f"Validated candidate {data['meta'].get('exported_candidate_id')}: {len(data['nodes'])} logical nodes, {len(data['physical'])} physical stops, {len(data['edges'])} bidirectional edges, 24 OD matrices.")
        print('Open in browser:',output.resolve())

if __name__=='__main__': main()
