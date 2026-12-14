"""Optional public data for the Harunolja trip planner.
No user location, secret, review or price guess is stored in the public snapshot.
"""
import datetime as dt
import json
import math
import os
import hashlib
import re
import time
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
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

class ParkingError(RuntimeError):
    """Only sanitized diagnostics: never include URL, key, or raw response."""

def tagname(s):
    return str(s).split("}")[-1]

def xml_obj(el):
    if not list(el): return (el.text or "").strip()
    result={}
    for child in el:
        k=tagname(child.tag);v=xml_obj(child)
        if k in result:
            if not isinstance(result[k],list): result[k]=[result[k]]
            result[k].append(v)
        else: result[k]=v
    return result

def safe_code(v):
    s=str(v or "").strip()
    return s if re.fullmatch(r"[A-Za-z0-9_-]{1,30}",s) else "unknown"

def get_field(d,*keys):
    for k in keys:
        if isinstance(d,dict) and k in d: return d[k]
    return None

def int_field(v):
    try:
        n=int(str(v).replace(",","").strip())
        return n if n>=0 else None
    except (TypeError,ValueError): return None

def parking_payload(body):
    """Handle standard-data JSON/XML, including error envelopes and single item."""
    try:
        decoded=body.decode("utf-8-sig")
    except UnicodeError:
        raise ParkingError("invalid_encoding") from None
    try:
        data=json.loads(decoded)
    except ValueError:
        try:
            el=ET.fromstring(body)
            data={tagname(el.tag):xml_obj(el)}
        except (ET.ParseError,ValueError):
            raise ParkingError("response_not_json_or_xml") from None
    if not isinstance(data,dict): raise ParkingError("unexpected_root")
    err=get_field(data,"OpenAPI_ServiceResponse","openApiServiceResponse")
    if isinstance(err,dict):
        h=get_field(err,"cmmMsgHeader","header") or {}
        raise ParkingError("api_code_"+safe_code(get_field(h,"returnReasonCode","resultCode","code")))
    root=data.get("response",data)
    if not isinstance(root,dict): raise ParkingError("response_wrapper_missing")
    h=get_field(root,"header")
    if isinstance(h,dict):
        code=get_field(h,"resultCode","code","returnReasonCode")
        if code is not None and str(code).strip() not in ("00","0","0000","NORMAL_CODE","OK"):
            raise ParkingError("api_code_"+safe_code(code))
    b=root.get("body",root)
    if not isinstance(b,dict): raise ParkingError("body_missing")
    total=int_field(get_field(b,"totalCount","totalcount","total_count"))
    if total is None: total=int_field(get_field(root,"totalCount","totalcount","total_count"))
    size=int_field(get_field(b,"numOfRows","numofrows","num_of_rows"))
    page=int_field(get_field(b,"pageNo","pageno","page_no"))
    rows=get_field(b,"items","item","data","records")
    if isinstance(rows,dict):
        rows=rows.get("item",rows if get_field(rows,"prkplceNm","PRKPLCE_NM","주차장명") is not None else None)
    if isinstance(rows,dict): rows=[rows]
    if rows is None or rows=="":
        if total==0:return [],total,size,page
        if rows is None:raise ParkingError("parking_items_missing")
        rows=[]
    if not isinstance(rows,list) or any(not isinstance(x,dict) for x in rows):
        raise ParkingError("parking_items_invalid")
    return rows,total,size,page

def parking_request(key,size,page):
    params={"type":"json","numOfRows":size,"pageNo":page,"serviceKey":key}
    url=PARK+"?"+urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"Harunolja/7.1","Accept":"application/json, application/xml","Connection":"close"})
            with urllib.request.urlopen(req,timeout=30) as response:
                raw=response.read(16*1024*1024+1)
            if len(raw)>16*1024*1024: raise ParkingError("response_too_large")
            return parking_payload(raw)
        except ParkingError: raise
        except urllib.error.HTTPError as exc:
            # Server error or 429 may be transient. Invalid request/key isn't.
            if exc.code not in (408,429,500,502,503,504):
                raise ParkingError("http_"+str(exc.code)) from None
            if attempt==2: raise ParkingError("http_"+str(exc.code)) from None
        except (OSError,TimeoutError) as exc:
            if attempt==2: raise ParkingError("transport_"+type(exc).__name__) from None
        if attempt<2: time.sleep(2*(attempt+1))
    raise ParkingError("transport_failed")

PARK_BATCH_PAGES=80
PARK_BATCH_SECONDS=360

def scan_parking(key,prior):
    # Resume an interrupted scan from the next unprocessed page.
    # A complete scan marks its time; an incomplete scan remains retryable.
    active=bool(isinstance(prior,dict) and prior.get("active") and fresh(prior.get("started"),7))
    if active:
        size=int_field(prior.get("size")) or 500
        page=int_field(prior.get("next_page")) or 1
        seen=int_field(prior.get("rows_seen")) or 0
        total=int_field(prior.get("total"));signature=prior.get("last_fingerprint","")
        started=prior.get("started",TODAY)
    else:
        size=500;page=1;seen=0;total=None;signature="";started=NOW.isoformat()
    records=[];finished=False;error="";pages_done=0
    deadline=time.monotonic()+PARK_BATCH_SECONDS
    while pages_done<PARK_BATCH_PAGES and time.monotonic()<deadline:
        try:
            rows,reported,actual_size,actual_page=parking_request(key,size,page)
            # Some data portals silently cap rows per page. Restart first page
            # at the effective size to avoid skipping any records.
            effective=actual_size if actual_size and actual_size<size else (
                len(rows) if rows and len(rows)<size and reported is not None and reported>len(rows) else size)
            if page==1 and effective<size:
                size=max(1,effective)
                print("Parking page size adjusted:",size)
                continue
            if actual_page is not None and actual_page not in (page,0):
                raise ParkingError("reported_page_mismatch")
            if reported is not None: total=reported
            if not rows:
                if total is not None and seen<total:
                    raise ParkingError("empty_page_before_total")
                finished=True
                break
            if not any(get_field(r,"prkplceNm","PRKPLCE_NM","주차장명") is not None for r in rows):
                raise ParkingError("parking_fields_missing")
            fp=hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            if signature and fp==signature: raise ParkingError("repeated_page")
            signature=fp
            records.extend(rows); seen+=len(rows); pages_done+=1
            # Preserve each processed page even when a later page fails.
            page+=1
            if (seen>=total if total is not None else len(rows)<size):
                finished=True
                break
            if pages_done==1 or pages_done%10==0:
                print("Parking progress:",seen,"of",total if total is not None else "unknown","next page",page)
        except ParkingError as exc:
            detail=str(exc)
            # First-page parameter/page size error: try the documented 100 rows.
            if page==1 and size>100 and detail in ("api_code_10","api_code_11","http_400","response_too_large"):
                size=100;print("Parking retry with 100 rows");continue
            # Numeric endpoint rejection is actionable, not an excuse to retry.
            error=detail
            print("Parking page failed:",page,detail)
            break
    if not records and not finished and not active:
        print("Parking first response unavailable:",error or "scan_time_limit")
    return records,{"active":not finished,"started":started,"next_page":page,"size":size,
                    "rows_seen":seen,"total":total,"last_fingerprint":signature,"error":error,
                    "pages_this_run":pages_done}

def collect_parking(targets,key,prior=None,old_records=None):
    raw,scan=scan_parking(key,prior or {})
    old_records=old_records or {}
    if not raw and scan.get("active") and scan.get("error") and not (prior or {}).get("active"):
        raise ParkingError(scan["error"])
    indexed={}
    for x in raw:
        # The canonical API uses lower camelCase; keep aliases for other
        # standard-data response representations.
        aliases={"PRKPLCE_NM":"prkplceNm","주차장명":"prkplceNm","LATITUDE":"latitude","위도":"latitude","LONGITUDE":"longitude","경도":"longitude"}
        x={**x,**{v:x[k] for k,v in aliases.items() if k in x and v not in x}}
        v=park_record(x)
        if v:indexed.setdefault(bucket(coords(v)),[]).append(v)
    if raw and not indexed:
        raise ParkingError("no_valid_parking_coordinates")
    result={}
    for eid,p in targets.items():
        a,b=bucket(p);candidates=[]
        old=(old_records.get(eid) or {}).get("parking") or {}
        # Only merge new pages from this scan. Previous complete snapshots are
        # retained by the caller if no new partial result exists.
        if old.get("scan_id")==scan["started"]:
            for x in old.get("points",[]):
                cp=coords(x)
                if cp and distance(p,cp)<=3:candidates.append((distance(p,cp),x))
        for i in range(a-2,a+3):
            for j in range(b-2,b+3):
                for x in indexed.get((i,j),[]):
                    d=distance(p,coords(x))
                    if d<=3:candidates.append((d,x))
        candidates.sort(key=lambda pair:pair[0]);seen=set();vals=[]
        for _,x in candidates:
            ident=(x["title"],x["address"])
            if ident not in seen:vals.append(x);seen.add(ident)
            if len(vals)>=5:break
        if vals or not scan["active"] or old.get("scan_id")==scan["started"]:
            result[eid]={"date":TODAY,"points":vals,"scan_id":scan["started"]}
    print("Parking scan:",scan["rows_seen"],"of",scan["total"] if scan["total"] is not None else "unknown",
          "targets with parking",sum(bool(x["points"]) for x in result.values()),"complete",not scan["active"])
    return result,scan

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
    parking_scan=old.get("parking_scan",{})
    if not isinstance(parking_scan,dict):parking_scan={}
    if k and (parking_scan.get("active") or not fresh(previous_park,7) or not any(v.get("parking") for v in rec.values())):
        try:
            data,parking_scan=collect_parking(target,k,parking_scan,rec)
            for eid,v in data.items(): rec[eid]["parking"]=v
            if not parking_scan["active"]:park_updated=TODAY
            status["parking"]={"state":"partial" if parking_scan["active"] else "success",
                "targets":sum(bool(v.get("parking",{}).get("points")) for v in rec.values()),
                "rows_seen":parking_scan.get("rows_seen"),"total":parking_scan.get("total"),
                "next_page":parking_scan.get("next_page"),"error":parking_scan.get("error")}
        except Exception as exc:
            detail=str(exc) if isinstance(exc,ParkingError) else type(exc).__name__
            status["parking"]={"state":"retained","reason":detail}
            print("Parking unavailable:",detail)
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
    result={"updated_at":NOW.isoformat(),"status":status,"parking_updated":park_updated,"parking_scan":parking_scan,"records":rec}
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
