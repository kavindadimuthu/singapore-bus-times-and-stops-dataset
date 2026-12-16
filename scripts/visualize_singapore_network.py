"""Create an offline interactive HTML dashboard from the generated v2 dataset.
Run: python visualize_singapore_network.py --data singapore_40_stops_v2
"""
import argparse
from pathlib import Path
import json
import html
import numpy as np
import pandas as pd
import networkx as nx
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from plotly.io import to_html


def read_data(folder):
    stops = pd.read_csv(folder / 'bus_stops.csv', dtype={'BusStopCode': str}).sort_values('stop_id')
    mapping = pd.read_csv(folder / 'stop_mapping.csv', dtype={'BusStopCode': str}).sort_values('stop_id')
    edges = pd.read_csv(folder / 'road_network.csv')
    ids = stops.stop_id.to_numpy(dtype=int)
    n = len(ids)
    if n == 0 or not np.array_equal(ids, np.arange(1, n + 1)):
        raise ValueError('Expected consecutive stop_id values 1..N.')
    if not np.array_equal(mapping.stop_id.to_numpy(), ids) or not np.array_equal(mapping.BusStopCode.to_numpy(), stops.BusStopCode.to_numpy()):
        raise ValueError('Stop mapping does not match bus_stops.csv.')
    coords = stops[['Longitude', 'Latitude']].to_numpy(dtype=float)
    if not np.isfinite(coords).all():
        raise ValueError('Missing or invalid stop coordinates.')
    if not set(edges.from_stop).union(edges.to_stop).issubset(set(ids)):
        raise ValueError('Unknown stop ID in road_network.csv.')
    if not np.isfinite(edges[['distance_km', 'travel_time_min']].to_numpy(dtype=float)).all():
        raise ValueError('Invalid network edge weights.')
    matrices = []
    for hour in range(24):
        df = pd.read_csv(folder / 'hourly_od' / f'od_{hour:02d}.csv')
        if list(df.columns) != [str(i) for i in ids] or df.shape != (n, n):
            raise ValueError(f'Unexpected OD shape or column order at hour {hour:02d}.')
        mat = df.to_numpy(dtype=float)
        if not np.isfinite(mat).all() or (mat < 0).any():
            raise ValueError(f'Invalid OD demand at hour {hour:02d}.')
        matrices.append(mat)
    cube = np.stack(matrices)
    if (np.diagonal(cube, axis1=1, axis2=2) != 0).any():
        raise ValueError('Expected zero diagonal in OD matrices.')
    summary_path = folder / 'hourly_summary.csv'
    if summary_path.exists():
        summary = pd.read_csv(summary_path).sort_values('hour')
        if 'integer_od_trips' in summary and (not np.array_equal(summary.hour.to_numpy(), np.arange(24)) or not np.allclose(summary.integer_od_trips, cube.sum(axis=(1, 2)))):
            raise ValueError('OD totals disagree with hourly_summary.csv.')
    return stops, edges, cube


def style(fig, title, height):
    fig.update_layout(template='plotly_white', title=title, height=height, margin=dict(l=65, r=40, t=100, b=70), font=dict(family='Arial', size=13))
    return fig


def network_plot(stops, edges, daily):
    ids = stops.stop_id.to_numpy()
    positions = {int(row.stop_id): (row.Longitude, row.Latitude) for row in stops.itertuples()}
    outgoing, incoming = daily.sum(axis=1), daily.sum(axis=0)
    activity = outgoing + incoming
    sizes = 9 + 16 * np.sqrt(activity / max(1, activity.max()))
    fig = go.Figure()
    # Draw arrows on straight stop-to-stop connections; not actual road geometry.
    ex, ey, mx, my, info = [], [], [], [], []
    for row in edges.itertuples():
        u, v = int(row.from_stop), int(row.to_stop)
        x0, y0 = positions[u]; x1, y1 = positions[v]
        ex.extend([x0, x1, None]); ey.extend([y0, y1, None])
        # Short arrow segment near the destination; for reverse links arrows appear at opposite ends.
        p, q = 0.55, 0.78
        fig.add_annotation(x=x0+q*(x1-x0), y=y0+q*(y1-y0), ax=x0+p*(x1-x0), ay=y0+p*(y1-y0), xref='x', yref='y', axref='x', ayref='y', text='', showarrow=True, arrowhead=2, arrowsize=1.1, arrowwidth=1.5, arrowcolor='#506579')
        mx.append((x0+x1)/2); my.append((y0+y1)/2)
        info.append(f'{u} → {v}<br>Distance: {row.distance_km:.3f} km<br>Estimated time: {row.travel_time_min:.2f} min')
    fig.add_trace(go.Scatter(x=ex, y=ey, mode='lines', line=dict(color='#8795a1', width=1.5), hoverinfo='skip', showlegend=False))
    fig.add_trace(go.Scatter(x=mx,y=my, mode='markers', marker=dict(size=10,color='rgba(0,0,0,0)'), text=info, hovertemplate='%{text}<extra></extra>', showlegend=False))
    descriptions = stops.get('Description', pd.Series(['']*len(stops))).fillna('').astype(str)
    custom = [[str(c), str(d), float(o), float(i)] for c,d,o,i in zip(stops.BusStopCode, descriptions,outgoing,incoming)]
    fig.add_trace(go.Scatter(x=stops.Longitude,y=stops.Latitude, mode='markers+text', text=ids, textposition='top center', marker=dict(size=sizes,color=activity, colorscale='Viridis', colorbar=dict(title='Daily trips<br>in + out'), line=dict(color='white',width=1)), customdata=custom, hovertemplate='Stop %{text}<br>Bus code: %{customdata[0]}<br>%{customdata[1]}<br>Outgoing: %{customdata[2]:,.2f}<br>Incoming: %{customdata[3]:,.2f}<extra></extra>', showlegend=False))
    fig.update_xaxes(title='Longitude', constrain='domain')
    fig.update_yaxes(title='Latitude', scaleanchor='x', scaleratio=1/np.cos(np.deg2rad(stops.Latitude.mean())))
    return style(fig,'1. Geographic network — arrows show directed edges',650)


def heatmap_plot(cube):
    daily = cube.sum(axis=0)
    n = cube.shape[1]; ids = list(range(1,n+1))
    peak = int(cube.sum(axis=(1,2)).argmax())
    offdiag = ~np.eye(n,dtype=bool)
    max_hour = max(1, float(cube.max()))
    def trace(mat, visible, limit):
        return go.Heatmap(z=mat, x=ids,y=ids, visible=visible, zmin=0,zmax=limit, colorscale=[[0,'#f4f5f7'],[0.000001,'#dce9f4'],[0.15,'#83b8df'],[0.5,'#337bb5'],[1,'#083967']], colorbar=dict(title='Trips'), hovertemplate='Origin %{y} → Destination %{x}<br>Trips: %{z:,.2f}<extra></extra>')
    def title(mat,label):
        zeros = 100*np.mean(mat[offdiag]==0) if n>1 else 0
        return f'2. OD matrix — {label} | Total: {mat.sum():,.2f} | Off-diagonal zeros: {zeros:.1f}%'
    fig = go.Figure([trace(mat,h==peak,max_hour) for h,mat in enumerate(cube)] + [trace(daily,False,max(1,float(daily.max())))])
    buttons = []
    for h,mat in enumerate(list(cube)+[daily]):
        label = f'{h:02d}:00–{h:02d}:59' if h<24 else 'Daily total'
        buttons.append(dict(label=label,method='update',args=[{'visible':[i==h for i in range(25)]},{'title.text':title(mat,label)}]))
    style(fig,title(cube[peak],f'{peak:02d}:00–{peak:02d}:59'),760)
    fig.update_layout(updatemenus=[dict(buttons=buttons,active=peak,x=0,y=1.10,xanchor='left',yanchor='top')], margin=dict(l=80,r=55,t=125,b=75))
    ticks = ids[::max(1,n//40)]
    fig.update_xaxes(title='Destination stop ID',tickmode='array',tickvals=ticks, tickangle=-90)
    fig.update_yaxes(title='Origin stop ID',tickmode='array',tickvals=ticks,autorange='reversed',scaleanchor='x',scaleratio=1)
    return fig


def demand_plot(cube):
    n = cube.shape[1]; labels=[f'{h:02d}:00' for h in range(24)]
    mask=~np.eye(n,dtype=bool)
    totals=cube.sum(axis=(1,2))
    zeros=100*(cube[:,mask]==0).mean(axis=1)
    fig=make_subplots(rows=2,cols=1,shared_xaxes=True,vertical_spacing=.15,subplot_titles=['Passenger demand per hour','Zero-demand OD pairs (excluding diagonal)'])
    fig.add_trace(go.Bar(x=labels,y=totals,marker_color='#2878a8',hovertemplate='%{x}<br>Trips: %{y:,.2f}<extra></extra>'),row=1,col=1)
    fig.add_trace(go.Bar(x=labels,y=zeros,marker_color='#778899',hovertemplate='%{x}<br>Zero pairs: %{y:.2f}%<extra></extra>'),row=2,col=1)
    fig.update_yaxes(title='Trips',row=1,col=1)
    fig.update_yaxes(title='Zero pairs (%)',range=[0,100],row=2,col=1)
    fig.update_xaxes(title='Hour of day (Singapore time)',tickangle=-45,row=2,col=1)
    fig.update_layout(showlegend=False)
    return style(fig,'3. Hourly demand and OD sparsity',620)


def stop_plot(daily):
    ids=[str(i) for i in range(1,len(daily)+1)]
    fig=go.Figure([go.Bar(x=ids,y=daily.sum(axis=1),name='Outgoing (origin)'),go.Bar(x=ids,y=daily.sum(axis=0),name='Incoming (destination)')])
    fig.update_layout(barmode='group',xaxis=dict(title='Stop ID',type='category',tickangle=-90),yaxis_title='Daily passenger trips')
    return style(fig,'4. Daily demand by stop',470)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=Path('singapore_40_stops_v2'))
    args=p.parse_args(); folder=args.data
    stops,edges,cube=read_data(folder)
    graph=nx.DiGraph(); graph.add_nodes_from(stops.stop_id); graph.add_edges_from(zip(edges.from_stop,edges.to_stop))
    totals=cube.sum(axis=(1,2)); n=len(stops); peak=int(totals.argmax()); daily=cube.sum(axis=0)
    metadata=''
    metadata_path = folder / 'reports' / 'network_summary.json'
    if not metadata_path.is_file():
        metadata_path = folder / 'network_summary.json'
    if metadata_path.is_file():
        m=json.loads(metadata_path.read_text(encoding='utf-8'))
        metadata=html.escape(f"{m.get('month','')} | {m.get('day_type','')} | Average over {m.get('days','?')} days")
    summary=f'{n} stops · {graph.number_of_edges()} directed edges · Strong connectivity: {nx.is_strongly_connected(graph)} · Daily trips: {daily.sum():,.2f} · Peak: {peak:02d}:00 ({totals[peak]:,.2f} trips)'
    figs=[network_plot(stops,edges,daily),heatmap_plot(cube),demand_plot(cube),stop_plot(daily)]
    charts='\n'.join(to_html(f,full_html=False,include_plotlyjs=(True if i==0 else False),config={'responsive':True,'displaylogo':False,'scrollZoom':True}) for i,f in enumerate(figs))
    out=folder/'network_dashboard.html'
    out.write_text(f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Singapore transit network dashboard</title><style>body{{font-family:Arial,sans-serif;color:#1c2938;background:#f2f5f8;margin:0;padding:24px}}main{{max-width:1200px;margin:auto}}.panel{{background:white;padding:20px;border-radius:12px;margin-bottom:16px}}.plotly-graph-div{{margin:18px 0;background:white}}p{{line-height:1.5}}</style></head><body><main><section class="panel"><h1>Singapore transit network dashboard</h1><p>{metadata}</p><p><b>{summary}</b></p><p>Hover over stops, edges and heatmap cells for details. Select an hour from the OD dropdown. The hourly heatmaps use a common color scale; the daily total uses its own scale. The network uses real stop coordinates, with straight schematic links rather than mapped road geometry. Incoming and outgoing totals include only trips within the selected network. A zero is zero in the exported matrix, not necessarily zero underlying observed demand before rounding.</p></section>{charts}</main></body></html>''',encoding='utf-8')
    print(summary)
    print(f'Open in browser: {out.resolve()}')

if __name__=='__main__':
    main()
