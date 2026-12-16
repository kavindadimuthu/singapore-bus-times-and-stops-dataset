"""Visualize ALL LTA BusRoutes and BusStops records on an interactive map.
Usage: python visualize_full_singapore_network_v3.py
Requires Python 3.9+ only; the HTML needs internet for Leaflet and OneMap basemap tiles.
"""
import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path
import re


def read_rows(path, required):
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        missing = set(required) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f'{path}: missing columns {sorted(missing)}. Use the original LTA CSV.')
        yield from reader


def stop_code(value):
    value = value.strip()
    return value.zfill(5) if value.isdigit() and len(value) <= 5 else ''


def service_key(value):
    return tuple((0, int(x)) if x.isdigit() else (1, x.upper())
                 for x in re.split(r'(\d+)', value))


def build_data(stops_file, routes_file):
    stops = {}
    invalid_stops = 0
    for row in read_rows(stops_file, ['BusStopCode', 'Latitude', 'Longitude']):
        code = stop_code(row['BusStopCode'])
        try:
            lat, lon = float(row['Latitude']), float(row['Longitude'])
        except (ValueError, TypeError):
            invalid_stops += 1
            continue
        if not code or not math.isfinite(lat) or not math.isfinite(lon) or not (1 <= lat <= 2 and 103 <= lon <= 105):
            invalid_stops += 1
            continue
        stops[code] = {'code': code, 'lat': lat, 'lon': lon,
                       'name': row.get('Description', ''), 'road': row.get('RoadName', ''), 'services': []}
    grouped = defaultdict(dict)
    bad_rows = 0
    duplicate_rows = 0
    for row in read_rows(routes_file, ['ServiceNo', 'Direction', 'StopSequence', 'BusStopCode']):
        service, direction = row['ServiceNo'].strip(), row['Direction'].strip()
        try:
            seq = int(row['StopSequence'])
        except (ValueError, TypeError):
            bad_rows += 1
            continue
        if not service or not direction or seq < 1:
            bad_rows += 1
            continue
        key = (service, direction)
        code = stop_code(row['BusStopCode'])
        if seq in grouped[key]:
            if grouped[key][seq] != code:
                raise ValueError(f'Conflicting stop codes for service {service}, direction {direction}, sequence {seq}')
            duplicate_rows += 1
        grouped[key][seq] = code
    routes = []
    missing_rows = 0
    gaps = 0
    services = sorted({s for s, d in grouped}, key=service_key)
    colors = {s: f'hsl({(i * 137.508) % 360:.3f}, {75 if i%3 else 88}%, {40+8*(i%3)}%)' for i, s in enumerate(services)}
    stop_services = defaultdict(set)
    for (service, direction), seqs in sorted(grouped.items(), key=lambda kv: (service_key(kv[0][0]), kv[0][1])):
        segments, current, codes = [], [], []
        previous = None
        for seq, code in sorted(seqs.items()):
            if previous is not None and seq != previous + 1:
                if len(current) >= 2:
                    segments.append(current)
                current = []
                gaps += 1
            previous = seq
            if code not in stops:
                if len(current) >= 2:
                    segments.append(current)
                current = []
                missing_rows += 1
                continue
            current.append([stops[code]['lat'], stops[code]['lon']])
            codes.append(code)
            stop_services[code].add(service)
        if len(current) >= 2:
            segments.append(current)
        routes.append({'service': service, 'direction': direction, 'segments': segments, 'stops': codes, 'color': colors[service]})
    if not any(r['segments'] for r in routes):
        raise ValueError('No drawable route connections. Check stop IDs and coordinates.')
    for code, stop in stops.items():
        stop['services'] = sorted(stop_services[code], key=service_key)
    return {'stops': list(stops.values()), 'routes': routes, 'services': services,
            'stats': {'stops': len(stops), 'services': len(services), 'directions': len(routes),
                      'missing_route_stop_records': missing_rows, 'sequence_gaps': gaps,
                      'invalid_stop_records': invalid_stops, 'invalid_route_records': bad_rows,
                      'duplicate_route_records': duplicate_rows,
                      'drawable_directions': sum(bool(r['segments']) for r in routes)}}


HTML = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Singapore Bus Network Explorer</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
*{box-sizing:border-box}body{margin:0;font:14px system-ui, sans-serif;color:#172b3d;background:#f3f6f8}header{padding:15px 20px;background:#132e40;color:white}h1{margin:0;font-size:22px}header p{margin:5px 0 0;color:#d7e7f0}main{display:grid;grid-template-columns:290px 1fr;min-height:calc(100vh - 85px)}aside{padding:16px;overflow:auto;background:white;border-right:1px solid #d8e0e6}#map{height:calc(100vh - 85px);min-height:520px;background:#f2f5f7}label{display:block;margin:12px 0 5px;font-weight:600}select,input,button{font:inherit}select,input[type=search],button{width:100%;padding:8px;border:1px solid #bac9d2;border-radius:5px;background:white}button{cursor:pointer;margin-top:9px;background:#eaf3f8}label.check{font-weight:400;display:flex;align-items:center;gap:6px}#legend{max-height:190px;overflow:auto;border-top:1px solid #ddd;margin-top:12px;padding-top:6px}.swatch{display:inline-block;width:20px;height:5px;margin-right:8px;vertical-align:middle}small{color:#526571;line-height:1.5;display:block}.stat{margin:12px 0;line-height:1.6}#status{margin:12px 0;color:#355369;font-weight:600}#error{padding:10px;color:#a32121;display:none}.leaflet-popup-content{max-height:240px;overflow:auto}@media(max-width:700px){main{display:flex;flex-direction:column}#map{height:65vh;min-height:360px}#legend{max-height:90px}}
</style></head><body><header><h1>Singapore Bus Network Explorer</h1><p>All services in your LTA CSV files · stop-to-stop network</p></header>
<main><aside><div id="stats" class="stat"></div><label for="search">Search bus service number</label><input type="search" id="search" placeholder="e.g. 107M">
<label for="service">Bus service</label><select id="service"></select>
<label for="direction">Direction</label><select id="direction"><option value="">Both / all directions</option></select>
<label class="check"><input type="checkbox" id="showStops"> Show bus stops</label>
<label class="check"><input type="checkbox" id="background"> Show other services faintly</label>
<button id="reset">Show full network</button><button id="fit">Zoom to selected routes</button>
<div id="status"></div><small>Click a route or stop for details. Select a service to see its stop sequence; dashed lines distinguish direction 2. Route lines connect consecutive stops, not exact road geometry. Shared segments may overlap. Basemap: Singapore Land Authority OneMap. Use the map layer selector to switch between street map, light grey map and no basemap. Some areas outside Singapore may have limited basemap coverage.</small><div id="tileStatus" role="status" style="margin-top:10px;color:#a32121"></div><div id="legend"></div><div id="error"></div></aside><div id="map"></div></main>
<script id="dataset" type="application/json">__DATA__</script><script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script><script>
const data = JSON.parse(document.getElementById('dataset').textContent);
const $ = id => document.getElementById(id);
if (!window.L) { $('error').style.display='block'; $('error').textContent='Map library could not load. Connect to the internet and reload this file.'; throw new Error('Leaflet unavailable'); }
const stopMap = new Map(data.stops.map(s=>[s.code,s]));
const map = L.map('map',{preferCanvas:true,minZoom:11,maxZoom:19}).setView([1.35,103.82],12);
// Official OneMap XYZ basemaps. Preserve the required logo and attribution.
const oneMapAttribution = '<img src="https://www.onemap.gov.sg/web-assets/images/logo/om_logo.png" style="height:20px;width:20px;vertical-align:middle;" alt="OneMap"/>&nbsp;<a href="https://www.onemap.gov.sg/" target="_blank" rel="noopener noreferrer">OneMap</a>&nbsp;&copy;&nbsp;contributors&nbsp;&#124;&nbsp;<a href="https://www.sla.gov.sg/" target="_blank" rel="noopener noreferrer">Singapore Land Authority</a>';
function makeBasemap(style){
    const layer=L.tileLayer('https://www.onemap.gov.sg/maps/tiles/'+style+'/{z}/{x}/{y}.png',{
        minZoom:11,maxZoom:19, noWrap:true, attribution:oneMapAttribution,
        bounds:L.latLngBounds([1.144,103.535],[1.494,104.502])
    });
    let failed=false;
    layer.on('loading',()=>{failed=false;$('tileStatus').textContent='';});
    layer.on('tileerror',()=>{failed=true;$('tileStatus').textContent='Some OneMap tiles could not load. Check your internet connection or try the other basemap. Route data remains visible.';});
    layer.on('load',()=>{if(!failed)$('tileStatus').textContent='';});
    return layer;
}
const defaultMap=makeBasemap('Default');
const greyMap=makeBasemap('GreyLite');
const blankMap=L.layerGroup();
defaultMap.addTo(map);
L.control.layers({'Street map (OneMap)':defaultMap,'Light grey (OneMap)':greyMap,'No basemap':blankMap},null,{collapsed:false,position:'topright'}).addTo(map);
map.on('baselayerchange',()=>{$('tileStatus').textContent='';});
map.attributionControl.addAttribution('Bus data: Singapore LTA DataMall');
L.control.scale({imperial:false}).addTo(map);
const faintLayer=L.layerGroup().addTo(map), routeLayer=L.layerGroup().addTo(map), stopLayer=L.layerGroup().addTo(map);
const routeRenderer=L.canvas({padding:0.4}), stopRenderer=L.canvas({padding:0.4});
function escapeHtml(s){return String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
function option(el,value,label){const o=document.createElement('option');o.value=value;o.textContent=label;el.appendChild(o);}
function servicesList(){const old=$('service').value;const q=$('search').value.trim().toLowerCase();$('service').replaceChildren();option($('service'),'','All services');for(const s of data.services){if(!q||s.toLowerCase().includes(q))option($('service'),s,s);}if([...$('service').options].some(o=>o.value===old))$('service').value=old;else if(q&&$('service').options.length===2)$('service').selectedIndex=1;}
function directionsList(){const old=$('direction').value;const service=$('service').value;const dirs=[...new Set(data.routes.filter(r=>!service||r.service===service).map(r=>r.direction))].sort();$('direction').replaceChildren();option($('direction'),'','Both / all directions');for(const d of dirs)option($('direction'),d,'Direction '+d);if(dirs.includes(old))$('direction').value=old;}
let current=[];let currentBounds=null;
function render(){const s=$('service').value,d=$('direction').value;const q=$('search').value.trim().toLowerCase();current=data.routes.filter(r=>(s?r.service===s:(!q||r.service.toLowerCase().includes(q)))&&(!d||r.direction===d));routeLayer.clearLayers();faintLayer.clearLayers();stopLayer.clearLayers();currentBounds=L.latLngBounds([]);const visibleStops=new Set();
function addRoute(r,faint){for(const seg of r.segments){const line=L.polyline(seg,{renderer:routeRenderer,color:faint?'#81909a':r.color,weight:faint?1:(s?4:2),opacity:faint?.14:(s?.9:.58),dashArray:(!faint&&r.direction==='2')?'7 5':null,interactive:!faint});if(!faint){line.bindTooltip('Bus '+escapeHtml(r.service)+' · Direction '+escapeHtml(r.direction));line.on('click',()=>{ $('search').value='';servicesList();$('service').value=r.service;directionsList();$('direction').value=r.direction;render();});for(const p of seg)currentBounds.extend(p);}line.addTo(faint?faintLayer:routeLayer);}}
if(s&&$('background').checked)for(const r of data.routes)if(!current.includes(r))addRoute(r,true);
for(const r of current){addRoute(r,false);for(const code of r.stops)visibleStops.add(code);}
if($('showStops').checked){const list=(!s&&!d&&!q)?data.stops:[...visibleStops].map(c=>stopMap.get(c));for(const stop of list){const seqs=current.filter(r=>r.service===s&&r.stops.includes(stop.code)).map(r=>'Direction '+escapeHtml(r.direction)+': position(s) '+r.stops.map((c,i)=>c===stop.code?i+1:null).filter(x=>x!==null).join(', '));L.circleMarker([stop.lat,stop.lon],{renderer:stopRenderer,radius:s?4:2.5,color:'#172b3d',weight:1,fillColor:'#fff',fillOpacity:.9}).bindTooltip(escapeHtml(stop.code)+' · '+escapeHtml(stop.name)).bindPopup('<b>'+escapeHtml(stop.code)+' · '+escapeHtml(stop.name)+'</b><br>'+escapeHtml(stop.road)+'<br>Services: '+escapeHtml(stop.services.join(', '))+(seqs.length?'<br>Positions in plotted stop list: '+seqs.join('<br>'):'')).addTo(stopLayer);}}
$('status').textContent=`Showing ${new Set(current.map(r=>r.service)).size} services, ${current.length} route-directions, ${visibleStops.size} route stops`;
$('legend').replaceChildren();for(const service of [...new Set(current.map(r=>r.service))]){const r=current.find(x=>x.service===service);const div=document.createElement('div');const sw=document.createElement('span');sw.className='swatch';sw.style.background=r.color;div.append(sw,document.createTextNode('Bus '+service));$('legend').append(div);}}
function fit(){if(currentBounds&&currentBounds.isValid())map.fitBounds(currentBounds.pad(.04),{maxZoom:16});}
$('stats').textContent=`${data.stats.stops.toLocaleString()} stops · ${data.stats.services} bus services · ${data.stats.directions} route-directions`;
$('search').oninput=()=>{servicesList();directionsList();render();};$('service').onchange=()=>{directionsList();render();fit();};$('direction').onchange=()=>{render();fit();};$('showStops').onchange=render;$('background').onchange=render;$('fit').onclick=fit;$('reset').onclick=()=>{$('search').value='';servicesList();$('service').value='';directionsList();$('direction').value='';render();fit();};servicesList();directionsList();render();fit();
</script></body></html>'''


def main():
    root = Path(__file__).resolve().parents[1]
    raw = root / 'data' / 'raw'
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stops', default=raw / 'bus_stops.csv')
    parser.add_argument('--routes', default=raw / 'bus_routes.csv')
    parser.add_argument('--output', default=root / 'visualizations' / 'singapore_full_network_v3.html')
    args = parser.parse_args()
    data = build_data(args.stops, args.routes)
    encoded = json.dumps(data, ensure_ascii=True, separators=(',', ':')).replace('<', '\\u003c')
    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(HTML.replace('__DATA__', encoded), encoding='utf-8')
    for name, value in data['stats'].items():
        print(f'{name}: {value:,}')
    print(f'Open in browser: {out.resolve()}')
    print('Internet connection required for Leaflet and OneMap basemap. No LTA API key is used by this script.')


if __name__ == '__main__':
    main()
