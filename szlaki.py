#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["numpy>=1.26,<2.5","scipy>=1.12","numba>=0.61","rasterio>=1.4","shapely>=2.1","pyproj>=3.6","osmium>=4.1","pillow>=10"]
# ///
"""Szlaki piesze OSM • samodzielny HTML i opcjonalnie GPX.
uv run --python 3.12 szlaki.py --gpx
uv run --python 3.12 szlaki.py --lat 49.70618 --lon 20.42168 --radius 40 --step 10 -o Limanowa.html
Alternatywnie: python -m pip install numpy scipy numba rasterio "shapely>=2.1" pyproj "osmium>=4.1" pillow
Następnie: python szlaki.py --help

Domyślnie Limanowa, 40 km. Pierwsze uruchomienie wymaga internetu.
Overpass pobiera relacje hiking/foot i należące do nich odcinki highway,
osobno przeszkody, wodę i etykiety. Przy limitach serwera można użyć
--pbf malopolskie.osm.pbf --pbf slovakia.osm.pbf (lokalne pliki z buforem).
Wysokości Copernicus GLO-30, przeszkody OSM do 2 km, przybliżony model.
Przy dużych promieniach zaplanuj kilka GB RAM. Pliki w --cache są trwałe,
zmień katalog, by odświeżyć dane. HTML działa lokalnie bez serwera.
"""

import argparse, base64, html, json, math, os, sys
from pathlib import Path
import numpy as np
from rasterio.features import rasterize
from rasterio.transform import from_origin
from numba import config


from engine import local, sample, classify, compute, layers, image, enrich, log


def cli():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--lat", type=float, default=49.70618, help="szerokość WGS84")
    p.add_argument("--lon", type=float, default=20.42168, help="długość WGS84")
    p.add_argument(
        "--radius", "--radius-km", type=float, default=40, help="promień mapy w km"
    )
    p.add_argument(
        "--step", type=int, default=10, help="odstęp próbek w metrach, domyślnie 10"
    )
    p.add_argument(
        "--range-km",
        type=int,
        default=100,
        help="zasięg widoku 5–100 km, domyślnie 100",
    )
    p.add_argument(
        "--spacing",
        type=int,
        default=1400,
        help="minimalny odstęp TOP 20 w m, domyślnie 1400",
    )
    p.add_argument(
        "--threads",
        type=int,
        default=min(8, config.NUMBA_NUM_THREADS),
        help="wątki CPU, domyślnie do 8",
    )
    p.add_argument("--cache", type=Path, default=Path(".scenic-cache"))
    p.add_argument(
        "--pbf",
        type=Path,
        action="append",
        help="własne dane OSM zamiast Overpass, można powtarzać",
    )
    p.add_argument("-o", "--output", type=Path, help="ścieżka HTML")
    p.add_argument("--gpx", action="store_true", help="zapisz osobny GPX obok mapy")
    p.add_argument(
        "--overpass",
        default="https://overpass-api.de/api/interpreter",
        help="adres API Overpass",
    )
    p.add_argument(
        "--geofabrik",
        action="store_true",
        help="pobierz całe wycinki regionalne PBF zamiast używać Overpass (duże pliki)",
    )
    from network import KINDS

    p.add_argument(
        "--kinds",
        choices=sorted(KINDS),
        nargs="+",
        default=["trail"],
        help="Kategorie dla PBF",
    )
    a = p.parse_args()
    if a.kinds != ["trail"] and not (a.pbf or a.geofabrik):
        p.error("Wybór kategorii w CLI wymaga PBF")
    if a.geofabrik and a.pbf:
        p.error("Wybierz --geofabrik albo --pbf")
    if not (
        -80 <= a.lat <= 80
        and -177 <= a.lon <= 177
        and 0.1 <= a.radius <= 40
        and 1 <= a.step <= 100
        and 5 <= a.range_km <= 100
        and a.spacing > 0
        and 1 <= a.threads <= config.NUMBA_NUM_THREADS
    ):
        p.error(
            "Zakresy: promień 0.1–40 km, krok 1–100 m, zasięg 5–100 km, szerokość ±80°, długość ±177°, odstęp >0, wątki 1–"
            + str(config.NUMBA_NUM_THREADS)
        )
    a.cache.mkdir(parents=True, exist_ok=True)
    if not a.output:
        a.output = Path(f"mapa_{a.lat}_{a.lon}_{a.radius:g}km.html")
    if a.output.suffix.lower() != ".html":
        p.error("Podaj nazwę z rozszerzeniem .html")
    a.output.parent.mkdir(exist_ok=True, parents=True)
    return a


def main():
    a = cli()
    key, roads, areas, places = local(a)
    q, lines, valid, data = sample(a, roads)
    scores, bg, mask = compute(a, key, q, [(g, z) for g, z in areas if z])
    water = [(g, 1) for g, z in areas if z == 0]
    if water:
        pix = 2 * a.span / len(bg)
        wet = rasterize(
            water,
            out_shape=bg.shape[:2],
            transform=from_origin(-a.span, a.span, pix, pix),
            dtype="uint8",
        )
        bg[wet == 1] = [124, 186, 215]
    log("Tworzę HTML")
    coords = np.column_stack(a.rev.transform(*q.T))[:, ::-1]
    seg = np.column_stack([lines, coords * 1e6, q * 10, scores * [10, 1]])
    data["bin"] = base64.b64encode(np.rint(seg).astype("<i4").tobytes()).decode()
    data["base"] = image(bg, "WEBP")
    labels = [
        [n, round(x), round(y), k]
        for x, y, n, k, alt in places
        if k in ["city", "town", "village", "hamlet", "suburb", "neighbourhood"]
    ]
    labels.sort(
        key=lambda t: (
            0 if t[3] in ("city", "town") else 1 if t[3] == "village" else 2,
            math.hypot(t[1], t[2]),
        )
    )
    data["labels"] = labels
    cls, inside = classify(a, q, areas)
    data["forest"] = cls.tolist()
    data["inside"] = inside.astype(int).tolist()
    data["layers"], data["top"], gpx = layers(
        a, q, scores, valid & mask & ~inside, coords, labels
    )
    place = min(
        (
            (math.hypot(x, y), n)
            for n, x, y, k in labels
            if k in ["city", "town", "village"]
        ),
        default=(0, "Mapa"),
    )[1]
    options, gpx = enrich(data, q, lines, places, a, gpx)
    values = {
        "OPTIONS": options,
        "RADIUS": str(a.r),
        "SPAN": str(a.span),
        "KM": f"{a.radius:g}",
        "PLACE": html.escape(place),
        "STEP": str(a.step),
        "LIMIT": str(a.range_km),
        "GAP": str(a.spacing),
        "CENTER": f"{a.lat:.5f}, {a.lon:.5f}",
        "TOPN": str(len(data["top"])),
        "GPXLINK": "data:application/gpx+xml;base64," + base64.b64encode(gpx).decode(),
        "DATAHERE": json.dumps(
            data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).replace("<", r"\u003c"),
    }
    import re

    page = re.sub(r"@@([A-Z]+)@@", lambda m: values[m[1]], TEMPLATE)
    tmp = a.output.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(page, encoding="utf8")
    tmp.replace(a.output)
    if a.gpx:
        a.output.with_suffix(".gpx").write_bytes(gpx)
    log("Gotowe:", a.output.resolve())


TEMPLATE = r"""<!doctype html><html lang=pl><meta charset=utf-8><meta name=viewport content="width=device-width, initial-scale=1"><title>@@PLACE@@ • Szlaki piesze</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#163737;background:#efeee5;font:14px system-ui;display:flex;height:100dvh}aside{width:326px;flex-shrink:0;background:#fffefa;padding:25px;overflow:auto;box-shadow:2px 0 16px #16373720;z-index:1}main{flex:1;position:relative;overflow:hidden}canvas{position:absolute;width:100%;height:100%;touch-action:none;cursor:grab}h1{font-size:27px;letter-spacing:-1px;margin:6px 0 8px}b.tag{font-size:11px;letter-spacing:2px;color:#207469}small,p{font-size:13px;color:#4f6664;line-height:1.5}p{margin:5px 0 15px}h3{font-size:14px;margin:18px 0 8px}button{background:white;border:1px solid #d5ded8;border-radius:8px;font:inherit;color:inherit;cursor:pointer;padding:7px}button:hover{background:#e8f4ed}.on,i{background:#105751;color:white}label{display:flex;align-items:center;gap:6px;cursor:pointer;margin:8px 0}input{accent-color:#105751}input[type=range]{width:100%;margin:0}#thr{display:flex;gap:5px}#thr button{flex:1;font-weight:bold}.legend{height:11px;border-radius:6px;background:linear-gradient(90deg,#acbadc,#00bdd7 16%,#5ed994 34%,#ffde42 52%,#ff7b21 74%,#d51137)}.row{display:flex;justify-content:space-between;font-size:12px;margin:4px 0 12px}.ctrl{position:absolute;top:15px;right:15px;display:grid;gap:4px}.ctrl button{font-size:21px;width:40px;height:40px;padding:0;box-shadow:0 1px 5px #0001}#list button{display:flex;align-items:center;width:100%;gap:8px;text-align:left;border:0;border-bottom:1px solid #e6e9e3;border-radius:0;padding:7px 0;background:transparent;font-size:13px}#list button:hover{color:#168471}i{border-radius:50%;font: bold 12px system-ui;padding:4px;width:24px;text-align:center}strong{margin-left:auto}footer,#scale{position:absolute;bottom:0;background:#ffffffdf;padding:4px 7px;font-size:10px}footer{right:0}a{color:#08665c}#scale{left:10px;bottom:20px;text-align:center;border-bottom:3px solid}#card{position:absolute;top:15px;left:15px;background:#fffefa;padding:14px;border-radius:10px;box-shadow:0 2px 14px #0002;line-height:1.7;max-width:76%}#card button{float:right;padding:0 6px;margin-left:10px}summary{cursor:pointer;font-size:13px;margin:16px 0 6px} @media(max-width:720px){body{flex-direction:column-reverse}aside{width:100%;height:36dvh;padding:14px 20px}h1{font-size:21px}b.tag{display:none}footer{font-size:9px}#scale{bottom:24px}}
aside{width:326px;padding:20px 24px}#sliders label{margin:8px 0 0;font-size:13px}#sliders strong{font-variant-numeric:tabular-nums;color:#09695e}section label{margin:4px 0}#card{max-width:min(310px,75%)}@media(max-width:720px){aside{width:100%;padding:12px 18px}}</style>
<aside><b class=tag>@@PLACE@@ &nbsp; / &nbsp; PROMIEŃ @@KM@@ KM</b><h1>Szlaki piesze</h1>
<p id=stat></p>
<div class=legend style="background:linear-gradient(90deg,#2844ac,#119cdb,#26ac79,#ffcb28,#ff7215,#cf052e)"></div>
<div class=row><span>0 · słaby</span><span id=mid></span><span id=max></span></div>
<div id=sliders></div>
<div style="display:flex;gap:6px;margin:12px 0"><button id=reset>Domyślne</button><button id=nice>Tylko 30+</button><button id=best>40+</button></div>
<label for="trail"><b>Szlak pieszy</b></label><input type=search placeholder="Szukaj szlaku lub szczytu" id=findTrail aria-label="Wyszukaj szlak"><select id=trail aria-label="Wybierz szlak">@@OPTIONS@@</select>
<label for="wood"><b>Położenie względem lasu</b></label><select id=wood>
<option value="all">Wszystkie odcinki</option><option value="out">Poza lasem · także przy granicy</option><option value="in">W lesie · także przy granicy</option><option value="0">Teren otwarty · ponad 15 m od lasu</option><option value="1">Skraj · do 15 m po obu stronach</option><option value="2">W głębi lasu · ponad 15 m od skraju</option></select>
<label><input type=checkbox id=peaks checked> Szczyty i wysokości</label>
<style>#findTrail{margin-bottom:5px}select,#findTrail{width:100%;font:inherit;color:#134942;background:white;padding:7px;border:1px solid #aac3bc;border-radius:6px}#card{max-height:70%;overflow:auto}</style><label><input id=color type=checkbox checked> Kolory widokowości</label>
<label><input id=top20 type=checkbox> TOP @@TOPN@@ panoram · min. @@GAP@@ m</label>
<a style="display:block;margin:12px 0;font-weight:600" download="panoramy.gpx" href="@@GPXLINK@@">↓ Pobierz TOP @@TOPN@@ w GPX</a>
<details><summary>Heatmapa i skupiska</summary><p id=desc></p><div id=thr></div>
<label><input id=heat type=checkbox> Zagęszczenie w promieniu 300 m</label>
<div class=legend></div><div class=row><span>Małe</span><span id=peak></span></div>
<input aria-label="Krycie heatmapy" id=alpha type=range min=0 max=100 value=75>
<label><input id=hot type=checkbox> Największe skupiska</label><div id=list></div></details>
<details><summary>Jak czytać mapę?</summary><p>Odcinki co ok. @@STEP@@ m. Niebieski oznacza niski wynik, czerwony wysoki. Suwak czerwieni zmienia skalę kolorów bez zmiany punktacji. Szare linie pokazują odfiltrowane szlaki. Filtr lasu używa granic landuse=forest i natural=wood w OSM. Położenie próbki względem obrysu nie przesądza o zwarciu koron drzew.</p><p>Panorama to suma kierunków z widokiem na co najmniej 5 km. Widoczność oszacowano w 72 kierunkach do @@LIMIT@@ km na modelu Copernicus DEM 30 m. Drzewa i budynki z OSM mają przybliżone wysokości. Ocena nie oznacza prawa przejazdu.</p><p>Ranking i heatmapa obejmują całą sieć szlaków z pominięciem lasów i bezpośredniego sąsiedztwa przeszkód. Ich ustawienia są niezależne od kolorów dróg.</p></details>
<small>Wyszukiwanie obejmuje nazwy szlaków i szczyty do 250 m od trasy. Środek mapy (@@CENTER@@). Kliknij odcinek, żeby sprawdzić wynik, panoramę i współrzędne.</small>
</aside>
<main><canvas></canvas><div class=ctrl><button id=plus aria-label="Powiększ">+</button><button id=minus aria-label="Pomniejsz">−</button><button id=home title="Cały obszar">⌂</button></div><div id=card hidden></div><div id=scale></div><footer>© <a href="https://osm.org/copyright" target="_blank">OpenStreetMap contributors</a> · Contains modified Copernicus DEM data (2021)</footer></main>
<script>
const data=@@DATAHERE@@;
const $=id=>document.getElementById(id),c=document.querySelector('canvas'),ctx=c.getContext('2d'),img=src=>{let i=new Image;i.onload=()=>draw();i.src=src;return i},bg=img(data.base),maps={},paths=data.roads.map(group=>{let path=new Path2D;for(let a of group){path.moveTo(a[0],-a[1]);for(let i=2;i<a.length;i+=2)path.lineTo(a[i],-a[i+1])}return path});
for(let k in data.layers)maps[k]=img(data.layers[k].heat)
let W,H,s,z=1,x=0,y=0,u,L,sel=null,markers=[];
const buf=Uint8Array.from(atob(data.bin),v=>v.charCodeAt(0)),seg=new Int32Array(buf.buffer),N=seg.length/12;
const sliders=[['low','Minimalna ocena',0,100,0,1,''],['cap','Czerwony od',10,100,42,1,''],['wide','Panorama ≥5 km od',0,360,0,5,'°'],['weight','Grubość linii',0.5,6,2.4,0.1,' px'],['opacity','Krycie szlaków',0,100,92,1,'%']];
for(let [id,t,a,b,v,st] of sliders)$('sliders').insertAdjacentHTML('beforeend','<label for="'+id+'">'+t+'<strong id="'+id+'Val"></strong></label><input type="range" min="'+a+'" max="'+b+'" value="'+v+'" step="'+st+'" id="'+id+'">');
const palette=['#2844ac','#119cdb','#26ac79','#ffcb28','#ff7215','#cf052e'];
let groups=[],visible=[],scheduled=false,matches=null;
function fit(){
 let route=+$('trail').value;
 if(!route&&(!matches||!matches.size)){x=0;y=0;z=1;return}
 let l=Infinity,r=-Infinity,b=Infinity,t=-Infinity;
 for(let i=0;i<seg.length;i+=12){if(route?!data.tracks[seg[i+5]].includes(route):!data.tracks[seg[i+5]].some(t=>matches.has(t)))continue;
 let A=seg[i+8]/10,B=seg[i+9]/10;l=Math.min(l,A);r=Math.max(r,A);b=Math.min(b,B);t=Math.max(t,B)}
 if(!isFinite(l))return;
 x=(l+r)/2;y=(b+t)/2;z=Math.max(1,Math.min(60,0.83*(2.18*@@RADIUS@@)/Math.min(W,H)*Math.min(W/Math.max(1,r-l),H/Math.max(1,t-b))));
}

function refresh(){
 for(let [id,t,a,b,v,st,unit] of sliders)$(id+'Val').textContent=$(id).value+unit;
 const cap=+$('cap').value,low=+$('low').value,wide=+$('wide').value,wood=$('wood').value,route=+$('trail').value;
 $('mid').textContent=cap/2;$('max').textContent=cap+'+ · wysoki';
 groups=Array.from({length:26},()=>new Map());visible=[];
 let len=0,last=-24,prev=null;
 for(let i=0;i<seg.length;i+=12){
 let j=i/12;if(route&&!data.tracks[seg[i+5]].includes(route))continue;if(!route&&matches&&!data.tracks[seg[i+5]].some(t=>matches.has(t)))continue;
if(wood!=='all'&&(wood==='out'?data.inside[j]:wood==='in'?!data.inside[j]:data.forest[j]!==Number(wood)))continue;
if(seg[i+10]<low*10||seg[i+11]<wide)continue;
 let a=seg[i]/10,b=seg[i+1]/10,d=seg[i+2]/10,e=seg[i+3]/10;
 let tileX=Math.floor(a/4000),tileY=Math.floor(b/4000),key=(tileX+10)*32+tileY+10;
 let group=groups[Math.min(25,Math.round(seg[i+10]*2.5/cap))];
 let g=group.get(key);if(!g){g=new Path2D;group.set(key,g)}if(last!==i-12||prev!==g||seg[i+5]!==seg[last+5])g.moveTo(a,-b);
 g.lineTo(d,-e);prev=g;last=i;visible.push(i);len+=data.lengths[i/12]/10}
 $('stat').textContent='Po filtrach ok. '+(Math.round(len/100)/10).toLocaleString('pl-PL')+' km · '+visible.length.toLocaleString('pl-PL')+' próbek';
}
function paint(){
 if(!$('color').checked)return;
 ctx.save();ctx.globalAlpha=$('opacity').value/100;ctx.lineCap='round';ctx.lineWidth=+$('weight').value*Math.min(2.6,Math.pow(z,.38))/s;
 groups.forEach((g,k)=>{let l=Math.min(4,Math.floor(k/5)),f=k/5-l;ctx.strokeStyle='rgb('+[1,3,5].map(i=>Math.round(parseInt(palette[l].slice(i,i+2),16)*(1-f)+parseInt(palette[l+1].slice(i,i+2),16)*f)).join(',')+')';for(let [key,path] of g){let mx=(Math.floor(key/32)-9.5)*4000,my=(key%32-9.5)*4000;if(Math.abs(mx-x)<W/(2*s)+2200&&Math.abs(my-y)<H/(2*s)+2200)ctx.stroke(path)}});ctx.restore()
}
function pick(a,b){
 let best=14,idx=-1;
 if($('color').checked&&+$('opacity').value>0)for(let i of visible){
 let ax=(seg[i]/10-x)*s+W/2-a,ay=(y-seg[i+1]/10)*s+H/2-b;
 let dx=(seg[i+2]-seg[i])*s/10,dy=(seg[i+1]-seg[i+3])*s/10;
 let t=Math.max(0,Math.min(1,-(ax*dx+ay*dy)/(dx*dx+dy*dy||1)));
 let d=Math.hypot(ax+t*dx,ay+t*dy);
 if(d<best){best=d;idx=i}}
 if(idx<0)return closeCard();
 let i=idx;
 show([seg[i+8]/10,seg[i+9]/10,seg[i+10]/10,seg[i+11],seg[i+6]/1e6,seg[i+7]/1e6,null,data.names[seg[i+5]]],name([,,,,,,,data.names[seg[i+5]]])+'<br><small>'+(['Teren otwarty','Skraj lasu','W głębi lasu'][data.forest[i/12]])+(data.inside[i/12]?' · w obrysie lasu':' · poza obrysem')+'</small>')
}
function preset(v){for(let [id,t,a,b,d] of sliders)$(id).value=d;$('low').value=v;if(!v){matches=null;x=y=0;z=1;$('findTrail').value='';$('trail').replaceChildren(new Option('Wszystkie szlaki ('+choices.length+')',''),...choices);$('wood').value='all';$('trail').value=''}$('color').checked=true;$('heat').checked=$('hot').checked=$('top20').checked=false;refresh();closeCard()}
$('reset').onclick=()=>preset(0);$('nice').onclick=()=>preset(30);$('best').onclick=()=>preset(40);

function name(p){let e=document.createElement('span');e.textContent=p[7];return e.innerHTML}
function choose(k){u=k;L=data.layers[k];$('thr').innerHTML='';for(let t of [25,30,35,40]){let b=document.createElement('button');b.textContent=t+'+';b.className=t==u?'on':'';b.onclick=()=>choose(t);$('thr').append(b)}
$('desc').textContent=L.count.toLocaleString('pl-PL')+' próbek z oceną ≥ '+u+' w promieniu @@KM@@ km od środka mapy. Próbki co ok. @@STEP@@ m.';$('peak').textContent='Maks. '+(L.hot[0]?.[6]||0)+' próbek';$('list').innerHTML='';L.hot.forEach((p,i)=>{let b=document.createElement('button');b.innerHTML='<i>'+(i+1)+'</i>'+name(p)+'<strong>'+p[6]+'</strong>';b.onclick=()=>{$('hot').checked=true;$('top20').checked=false;x=p[0];y=p[1];z=5;limit();show(p,name(p))};$('list').append(b)});closeCard()}
function draw(){if(!L)return;let r=Math.min(devicePixelRatio,2);W=c.clientWidth;H=c.clientHeight;c.width=W*r;c.height=H*r;s=Math.min(W,H)/(2.18*@@RADIUS@@)*z;ctx.scale(r,r);let X=a=>W/2+(a-x)*s,Y=b=>H/2-(b-y)*s;
ctx.fillStyle="#e4e6df";ctx.fillRect(0,0,W,H);ctx.save();ctx.translate(X(0),Y(0));ctx.scale(s,s);if(bg.complete)ctx.drawImage(bg,-@@SPAN@@,-@@SPAN@@,2*@@SPAN@@,2*@@SPAN@@);
ctx.save();ctx.beginPath();ctx.arc(0,0,@@RADIUS@@,0,7);ctx.clip();ctx.globalAlpha=$('alpha').value/100;if($('heat').checked&&maps[u].complete)ctx.drawImage(maps[u],-@@RADIUS@@,-@@RADIUS@@,2*@@RADIUS@@,2*@@RADIUS@@);ctx.restore();
ctx.lineJoin='round';for(let i=0;i<5;i++){if(i===0&&z<1.6)continue;let w=[.55,.65,1.1,1.6,2.1][i]*Math.min(3,Math.sqrt(z));ctx.lineWidth=(w+.75)/s;ctx.strokeStyle='#66686570';ctx.stroke(paths[i]);if(i>=2){ctx.lineWidth=w/s;ctx.strokeStyle='#fffdf7';ctx.stroke(paths[i])}ctx.setLineDash([])}
paint();ctx.beginPath();ctx.arc(0,0,@@RADIUS@@,0,7);ctx.strokeStyle='#39585699';ctx.lineWidth=1.3/s;ctx.setLineDash([6/s,4/s]);ctx.stroke();ctx.restore()
function dot(a,b,r,color){ctx.fillStyle=color;ctx.beginPath();ctx.arc(a,b,r,0,7);ctx.fill()}
ctx.strokeStyle='#173339';ctx.lineWidth=2;ctx.beginPath();ctx.arc(X(0),Y(0),5,0,7);ctx.stroke();dot(X(0),Y(0),2,'white');markers=[];function add(arr,flag){arr.forEach((p,i)=>markers.push([X(p[0]),Y(p[1]),p,i+1,flag]))}
if($('top20').checked)add(data.top,false);if($('hot').checked)add(L.hot,true);
ctx.textBaseline='middle';ctx.textAlign='center';ctx.lineJoin='round';let boxes=markers.map(([a,b])=>[a-14,b-14,a+14,b+14]);
if($('peaks').checked)for(let [n,a,b,h] of data.peaks){
let A=X(a),B=Y(b);if(A<0||B<0||A>W||B>H)continue;
if(z<2.8&&!['Mogielica','Ćwilin','Łopień','Luboń Wielki','Lackowa','Lubomir','Turbacz','Kudłoń','Gorc','Jaworz','Modyń','Ciecień','Luboń','Lubogoszcz','Radziejowa','Trzy Korony','Sokolica','Lubań','Radziejowa','Wysoka','Wysokie Skałki','Przehyba','Wysoki Wierch','Wielki Rogacz','Dzwonkówka','Wysoki Groń','Palenica','Bryjarka','Wielka Przehyba','Marszałek'].includes(n))continue;
ctx.beginPath();ctx.moveTo(A,B-5);ctx.lineTo(A-5,B+4);ctx.lineTo(A+5,B+4);ctx.closePath();ctx.lineWidth=2;ctx.strokeStyle='white';ctx.stroke();ctx.fillStyle='#59411f';ctx.fill();
let label=n+(h?' '+h+' m':'');ctx.font='italic 600 11px system-ui';let w=ctx.measureText(label).width/2+2;
for(let D of [B-13,B+13]){if(boxes.some(([l,m,r,h])=>A+w>l&&A-w<r&&D+8>m&&D-8<h))continue;boxes.push([A-w,D-8,A+w,D+8]);ctx.strokeStyle='#fffef5';ctx.lineWidth=3;ctx.strokeText(label,A,D);ctx.fillText(label,A,D);break}}
for(let [n,a,b,t] of data.labels){
if(!['city','town','village'].includes(t)&&z<4)continue;
if(X(a)<-60||Y(b)<-20||X(a)>W+60||Y(b)>H+20)continue;
if(z<1.65&&t=="village"&&data.labels.length>100&&data.labels.findIndex(v=>v[0]===n)>55)continue;
let A=X(a),B=Y(b),size=t=='town'?16:t=='village'?12:11;ctx.font=(t=='town'?'750 ':'600 ')+size+'px system-ui';let w=ctx.measureText(n).width/2+3;
for(let off of [0,24,-24]){let D=B+off;if(boxes.some(([l,m,r,h])=>A+w>l&&A-w<r&&D+9>m&&D-9<h))continue;boxes.push([A-w,D-9,A+w,D+9]);ctx.lineWidth=3.5;ctx.strokeStyle='#fffef5ed';ctx.strokeText(n,A,D);ctx.fillStyle='#283e39';ctx.fillText(n,A,D);break}}
for(let [a,b,p,i,flag] of markers){dot(a,b,flag?14:11,'white');dot(a,b,flag?12:9,flag?'#105751':'#573e90');ctx.font='bold 11px system-ui';ctx.fillStyle='white';ctx.fillText(i,a,b)}
if(sel&&sel[6]){ctx.strokeStyle="#173636";ctx.lineWidth=1.5;ctx.setLineDash([5,4]);ctx.beginPath();ctx.arc(X(sel[0]),Y(sel[1]),300*s,0,7);ctx.stroke();ctx.setLineDash([])}if(sel){ctx.strokeStyle='#132e35';ctx.lineWidth=2;ctx.beginPath();ctx.arc(X(sel[0]),Y(sel[1]),17,0,7);ctx.stroke()}
let m=[20000,10000,5000,2000,1000,500,250,100,50,25,10,5,2,1,.5,.1].find(m=>m*s<130)||.1;$('scale').style.width=m*s+'px';$('scale').textContent=m>=1000?m/1000+' km':m+' m'}
function closeCard(){sel=null;$('card').hidden=true;draw()}
function show(p,title){sel=p;$('card').hidden=false;$('card').innerHTML='<button onclick="closeCard()">×</button><b>'+title+'</b><br>'+(p[6]?p[6]+' próbek w promieniu 300 m<br>':'')+'Ocena punktu '+p[2]+'/100 · ≥5 km w '+p[3]+'°<br><a target="_blank" href="https://www.google.com/maps?q='+p[4]+','+p[5]+'">'+p[4]+', '+p[5]+' ↗</a>';draw()}
function zoom(f,a=W/2,b=H/2){let old=z;z=Math.min(75,Math.max(1,z*f));x+=(a-W/2)/s*(1-old/z);y-=(b-H/2)/s*(1-old/z);limit()}
function limit(){let d=1.08*@@RADIUS@@*(1-1/z);x=Math.max(-d,Math.min(d,x));y=Math.max(-d,Math.min(d,y));redraw()}
c.onwheel=e=>{e.preventDefault();zoom(e.deltaY<0?1.32:1/1.32,e.offsetX,e.offsetY)}
let frame=0;function redraw(){if(!frame)frame=requestAnimationFrame(()=>{frame=0;draw()})}let drag;c.onpointerdown=e=>{c.setPointerCapture(e.pointerId);drag=[e.offsetX,e.offsetY,x,y]};c.onpointermove=e=>{if(!drag)return;x=drag[2]-(e.offsetX-drag[0])/s;y=drag[3]+(e.offsetY-drag[1])/s;limit()};c.onpointercancel=()=>drag=null;c.onpointerup=e=>{let a=e.offsetX,b=e.offsetY,click=drag&&Math.hypot(a-drag[0],b-drag[1])<6;drag=null;if(!click)return;for(let [A,B,p,i,flag] of markers.slice().reverse())if(Math.hypot(a-A,b-B)<15)return show(p,flag?name(p):'TOP · nr '+i);pick(a,b)}
$('home').onclick=()=>{x=y=0;z=1;closeCard()};$('plus').onclick=()=>zoom(1.6);$('minus').onclick=()=>zoom(1/1.6);document.querySelectorAll('input').forEach(i=>i.oninput=()=>{if(i.checked&&i.id=='top20')$('hot').checked=false;if(i.checked&&i.id=='hot')$('top20').checked=false;if(!scheduled){scheduled=true;requestAnimationFrame(()=>{scheduled=false;refresh();closeCard()})}});if(!data.top.length){$('top20').parentNode.hidden=true;$('top20').parentNode.style.display='none';document.querySelector('[download]').style.display='none'}
$('trail').onchange=()=>{fit();refresh();closeCard()};$('wood').onchange=()=>{refresh();closeCard()};const choices=Array.from($('trail').options).slice(1);
function fold(t){return t.toLowerCase().replaceAll('ł','l').normalize('NFD').replace(/[̀-ͯ]/g,'')}
let searchTimer;
$('findTrail').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{
 let txt=fold($('findTrail').value.trim());let options=choices.filter(o=>(fold(o.textContent).includes(txt)||fold(data.peakwords[o.value]||'').includes(txt)));
 matches=txt?new Set(options.map(o=>Number(o.value))):null;
 $('trail').replaceChildren(new Option(txt?(options.length?'Pasujące szlaki ('+options.length+')':'Brak wyników'):'Wszystkie szlaki ('+choices.length+')',''),...options);
 $('trail').selectedIndex=options.length===1?1:0;$('trail').onchange()},200)};
window.onresize=draw;refresh();choose(30)
</script></html>"""

if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(f"Błąd: {exc}")
