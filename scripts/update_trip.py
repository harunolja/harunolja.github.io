"""Optional public data for the Harunolja trip planner.
No user location, secret, review or price guess is stored in the public snapshot.
"""
import datetime as dt
import json
import math
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from zoneinfo import ZoneInfo

# Reuse the proven response parsing and credential-protected transport.
from update_events import request_json, parse_payload, pages, tour_params, text, safe_url

KST = ZoneInfo("Asia/Seoul")
NOW = dt.datetime.now(KST)
TODAY = NOW.date().isoformat()
OUT = Path("data/trip.json")
TOUR = "https://apis.data.go.kr/B551011/KorService2/"
PARK = "https://api.data.go.kr/openapi/tn_pubr_prkplce_info_api"
WEATHER = "https://apis.data.go.kr/1360000/VilageFcstInfoService_2.0/getVilageFcst"
MAX_NEARBY = 24
MAX_WEATHER_GRIDS = 100

def read(path, default):
    try:
        d=json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d,dict) else default
    except (OSError,ValueError): return default

def optional_key(name):
    from urllib.parse import unquote
    return unquote(os.environ.get(name,"").strip())

def coords(obj):
    try:
        a=float(obj.get("latitude"))
        b=float(obj.get("longitude"))
        return (a,b) if 32<=a<=40 and 122<=b<=133 else None
    except (TypeError,ValueError): return None

def distance(a,b):
    dlat,dlon=math.radians(b[0]-a[0]),math.radians(b[1]-a[1])
    h=math.sin(dlat/2)**2+math.cos(math.radians(a[0]))*math.cos(math.radians(b[0]))*math.sin(dlon/2)**2
    return 6371*2*math.asin(math.sqrt(max(0,min(1,h))))

def coord_key(p):
    return ",".join(f"{v:.4f}" for v in p)

def fresh(stamp,days):
    try:
        return 0<=(NOW.date()-dt.date.fromisoformat(stamp[:10])).days<days
    except (TypeError,ValueError): return False

def clean_amenity(x,kind):
    p=coords({"latitude":x.get("mapy"),"longitude":x.get("mapx")})
    if not p or not text(x.get("title")): return None
    category="cafe" if kind=="food" and x.get("cat3")=="A05020900" else kind
    return {"id":"amenity-"+str(x.get("contentid") or ""),
            "kind":category,"title":text(x.get("title")),
            "address":text(x.get("addr1")),"latitude":p[0],"longitude":p[1],
            "phone":text(x.get("tel")),"image":safe_url(x.get("firstimage") or x.get("firstimage2")),
            "source":"한국관광공사 TourAPI"}

def near_for(e,p,key):
    result={}
    # Search nearby food, cafés/teahouses and accommodation separately.
    # API results are a directory, not a rating/review ranking.
    for typ,kind,extra,radius in ((39,"food",{},5000),(39,"cafe",{"cat1":"A05","cat2":"A0502","cat3":"A05020900"},5000),(32,"stay",{},10000)):
        try:
            rows,_=parse_payload(request_json(TOUR+"locationBasedList2",tour_params(
                mapX=p[1],mapY=p[0],radius=radius,contentTypeId=typ,numOfRows=30,pageNo=1,**extra),key))
            normalized=[]
            for x in rows:
                v=clean_amenity(x,kind)
                if not v or not v["id"].removeprefix("amenity-") or (kind=="food" and v["kind"]!="food"): continue
                d=distance(p,coords(v))
                if d<=radius/1000:
                    normalized.append((d,v))
            normalized.sort(key=lambda pair:pair[0])
            result[kind]={"date":TODAY,"points":[v for _,v in normalized[:5]]}
        except Exception as exc:
            print("Nearby source failed:",kind,type(exc).__name__)
            # Preserve other categories and last successful category.
    return result

def park_record(x):
    p=coords(x)
    name=text(x.get("prkplceNm"))
    if not p or not name: return None
    return {"title":name,"address":text(x.get("rdnmadr") or x.get("lnmadr")),
            "latitude":p[0],"longitude":p[1],
            "type":text(x.get("prkplceSe")),"charge":text(x.get("parkingchrgeInfo")),
            "basic_minutes":text(x.get("basicTime")),"basic_charge":text(x.get("basicCharge")),
            "extra_minutes":text(x.get("addUnitTime")),"extra_charge":text(x.get("addUnitCharge")),
            "daily_charge":text(x.get("dayCmmtkt")),"capacity":text(x.get("prkcmprt")),
            "hours":text(x.get("operDay")),"weekday_open":text(x.get("weekdayOperOpenHhmm")),
            "weekday_close":text(x.get("weekdayOperColseHhmm")),
            "phone":text(x.get("phoneNumber")),"reference_date":text(x.get("referenceDate")),
            "note":text(x.get("spcmnt")),"source":"전국주차장정보표준데이터"}

def bucket(p):
    return math.floor(p[0]/0.04),math.floor(p[1]/0.04)

def collect_parking(targets,key):
    raw=pages(PARK,{"type":"json"},key,size=1000,limit=100)
    indexed={}
    for x in raw:
        v=park_record(x)
        if v:
            indexed.setdefault(bucket(coords(v)),[]).append(v)
    if not indexed: raise RuntimeError("No valid parking coordinates")
    result={}
    for eid,p in targets.items():
        a,b=bucket(p); candidates=[]
        for i in range(a-2,a+3):
            for j in range(b-2,b+3):
                for x in indexed.get((i,j),[]):
                    d=distance(p,coords(x))
                    if d<=3:
                        candidates.append((d,x))
        candidates.sort(key=lambda pair:pair[0])
        seen=set(); vals=[]
        for _,x in candidates:
            ident=(x["title"],x["address"])
            if ident not in seen:
                vals.append(x);seen.add(ident)
            if len(vals)>=5: break
        result[eid]={"date":TODAY,"points":vals}
    print("Parking data matched",len(raw),"rows to",len(result),"targets")
    return result

def grid(p):
    # Korea Meteorological Administration DFS Lambert conformal conic grid
    # parameters: Earth radius 6371.00877 km, 5 km grid, standard parallels 30/60,
    # reference meridian 126, origin latitude 38, origin grid 43/136.
    re_=6371.00877/5
    rad=math.pi/180
    slat1=30*rad; slat2=60*rad; olon=126*rad; olat=38*rad
    sn=math.log(math.cos(slat1)/math.cos(slat2))/math.log(math.tan(math.pi/4+slat2/2)/math.tan(math.pi/4+slat1/2))
    sf=math.tan(math.pi/4+slat1/2)**sn*math.cos(slat1)/sn
    ro=re_*sf/math.tan(math.pi/4+olat/2)**sn
    ra=re_*sf/math.tan(math.pi/4+p[0]*rad/2)**sn
    theta=(p[1]*rad-olon+math.pi)%(2*math.pi)-math.pi
    theta*=sn
    return (math.floor(ra*math.sin(theta)+43+.5),math.floor(ro-ra*math.cos(theta)+136+.5))

def latest_base(now):
    # Wait 25 minutes after each official issuance time.
    cutoff=now-dt.timedelta(minutes=25)
    hours=(2,5,8,11,14,17,20,23)
    valid=[h for h in hours if h<=cutoff.hour]
    d=cutoff.date()
    if valid: h=valid[-1]
    else: d-=dt.timedelta(days=1); h=23
    return d.strftime("%Y%m%d"),f"{h:02}00"

def parse_weather(rows):
    grouped={}
    for x in rows:
        if x.get("fcstDate")!=NOW.strftime("%Y%m%d"): continue
        t=x.get("fcstTime")
        if not str(t).isdigit() or len(str(t))!=4: continue
        c=x.get("category")
        if c not in ("TMP","SKY","PTY","POP"): continue
        try: v=float(x.get("fcstValue"))
        except (TypeError,ValueError): continue
        if not math.isfinite(v): continue
        grouped.setdefault(t,{})[c]=v
    result=[]
    for hour,values in sorted(grouped.items()):
        if "TMP" not in values or not -60<=values["TMP"]<=60: continue
        result.append({"time":hour,"temp":values["TMP"],"sky":values.get("SKY"),
                       "precip":values.get("PTY"),"pop":values.get("POP")})
    return result

def get_weather(xy,key,base_date,base_time):
    nx,ny=xy
    rows,_=parse_payload(request_json(WEATHER,{"numOfRows":1000,"pageNo":1,"dataType":"JSON",
                "base_date":base_date,"base_time":base_time,"nx":nx,"ny":ny},key))
    hours=parse_weather(rows)
    if not hours: raise RuntimeError("No today's forecast")
    issue=f"{base_date[:4]}-{base_date[4:6]}-{base_date[6:]} {base_time[:2]}:{base_time[2:]} KST"
    return {"date":TODAY,"issued":issue,"hours":hours,"source":"기상청 단기예보"}

def main():
    events=read("data/events.json",{}).get("events",[])
    places=read("data/places.json",{}).get("places",[])
    entries={str(e["id"]):e for e in events+places if isinstance(e,dict) and e.get("id") and coords(e)}
    target={eid:coords(e) for eid,e in entries.items()}
    old=read(OUT,{})
    old_rec=old.get("records",{}) if isinstance(old.get("records"),dict) else {}
    rec={}; status={}
    todo=[]; weather_grids={}
    for eid,p in target.items():
        prior=old_rec.get(eid,{})
        if not isinstance(prior,dict) or prior.get("coordinate")!=coord_key(p): prior={}
        nearby={k:v for k,v in (prior.get("nearby") or {}).items() if isinstance(v,dict) and fresh(v.get("date"),30)}
        park=prior.get("parking") or {}
        if not fresh(park.get("date"),35): park={}
        wx=prior.get("weather") or {}
        if wx.get("date")!=TODAY: wx={}
        rec[eid]={"coordinate":coord_key(p),"nearby":nearby,"parking":park,"weather":wx}
        if any(not fresh((nearby.get(k) or {}).get("date"),14) for k in ("food","cafe","stay")):
            newest=min((nearby.get(k,{}).get("date","") for k in ("food","cafe","stay")),default="")
            # new data first, events before general places, oldest cached next
            todo.append((bool(newest),entries[eid].get("kind")!="event",newest,eid))
        g=grid(p);weather_grids.setdefault(g,[]).append(eid)
    todo.sort()
    k=optional_key("TOUR_API_KEY")
    if k:
        n=0
        # Moderate parallelism; all transport failures are isolated.
        batch=todo[:MAX_NEARBY]
        # Probe one target first so invalid credentials do not spam the API.
        if batch:
            first=batch[0][-1]
            try:
                probe=near_for(entries[first],target[first],k)
                rec[first]["nearby"].update(probe);n+=bool(probe)
            except Exception as exc:
                probe={};print("Amenities probe failed",type(exc).__name__)
            if probe:
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futures={pool.submit(near_for,entries[eid],target[eid],k):eid for *_,eid in batch[1:]}
                    for f in as_completed(futures):
                        eid=futures[f]
                        try:
                            data=f.result();rec[eid]["nearby"].update(data);n+=bool(data)
                        except Exception as exc: print("Amenities failed",type(exc).__name__)
        status["nearby"]={"state":"success" if n else "retained","updated_targets":n}
    else: status["nearby"]={"state":"key_missing"}
    k=optional_key("PARKING_API_KEY")
    previous_park=old.get("parking_updated","")
    park_updated=previous_park
    if k and (not fresh(previous_park,7) or not any(v.get("parking") for v in rec.values())):
        try:
            data=collect_parking(target,k)
            for eid,v in data.items(): rec[eid]["parking"]=v
            park_updated=TODAY;status["parking"]={"state":"success","targets":len(data)}
        except Exception as exc:
            status["parking"]={"state":"retained","reason":type(exc).__name__}
            print("Parking unavailable:",type(exc).__name__)
    else: status["parking"]={"state":"retained" if k else "key_missing","updated":park_updated}
    k=optional_key("WEATHER_API_KEY")
    if k:
        base_date,base_time=latest_base(NOW)
        # Prioritize the grids with events, then the grids containing most places.
        order=sorted(weather_grids,key=lambda g:(not any(entries[i].get("kind")=="event" for i in weather_grids[g]),-len(weather_grids[g]),g))
        n=0
        batch=order[:MAX_WEATHER_GRIDS]
        # Probe one grid; if the key or endpoint is invalid, keep today's cache.
        if batch:
            try:
                wx=get_weather(batch[0],k,base_date,base_time);n+=1
                for eid in weather_grids[batch[0]]: rec[eid]["weather"]=wx
            except Exception as exc:
                print("Weather probe unavailable",type(exc).__name__)
            if n:
                with ThreadPoolExecutor(max_workers=5) as pool:
                    futures={pool.submit(get_weather,g,k,base_date,base_time):g for g in batch[1:]}
                    for f in as_completed(futures):
                        try:
                            wx=f.result();n+=1
                            for eid in weather_grids[futures[f]]: rec[eid]["weather"]=wx
                        except Exception as exc: print("Weather unavailable",type(exc).__name__)
        status["weather"]={"state":"success" if n else "retained","grids":n}
    else: status["weather"]={"state":"key_missing"}
    result={"updated_at":NOW.isoformat(),"status":status,"parking_updated":park_updated,"records":rec}
    OUT.parent.mkdir(exist_ok=True)
    tmp=OUT.with_suffix(".tmp");tmp.write_text(json.dumps(result,ensure_ascii=False,separators=(",",":")),encoding="utf-8");tmp.replace(OUT)
    print("TRIP SUMMARY",json.dumps(status,ensure_ascii=False))

if __name__=="__main__":
    try: main()
    except Exception as exc:
        print("Optional trip collection failed:",type(exc).__name__)
        if not OUT.exists():
            OUT.parent.mkdir(exist_ok=True)
            OUT.write_text('{"status":{"state":"failed"},"records":{}}',encoding="utf-8")
