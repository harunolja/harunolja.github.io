"""Collect public YouTube candidates for the previous/current calendar year.
Only deploy fresh data; never commit YouTube API metadata to repository history.
"""
import datetime as dt
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

TODAY = dt.datetime.now(ZoneInfo("Asia/Seoul")).date()
NOW = dt.datetime.now(dt.timezone.utc)
YEARS = [TODAY.year-1, TODAY.year]
MAX_SEARCHES = 70
MAX_AGE_DAYS = 21
REFRESH_DAYS = 14
API = "https://www.googleapis.com/youtube/v3/"
PREVIOUS = "https://harunolja.github.io/data/media.json"
OUT = Path("public/data/media.json")
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
STATUS = {"state":"waiting","searches":0,"refreshed_groups":0,"retained_groups":0}

class APIError(Exception):
    pass

def fetch(url, params=None, timeout=18, key=None):
    params=dict(params or {})
    if key: params["key"]=key
    if params: url += "?" + urllib.parse.urlencode(params)
    req=urllib.request.Request(url,headers={"User-Agent":"Harunolja/6.0","Accept":"application/json"})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as exc:
        # Don't print URLs, response bodies, or API keys.
        raise APIError("HTTP "+str(exc.code)) from None
    except (OSError,ValueError) as exc:
        raise APIError(type(exc).__name__) from None

def normalize(s):
    return re.sub(r"[^0-9a-z가-힣]","",str(s or "").lower())

def clean_title(s):
    s=re.sub(r"\b20\d{2}\s*년?", "", str(s or ""))
    s=re.sub(r"제\s*\d+\s*회","",s)
    return re.sub(r"\s+"," ",s).strip(" -·|")

def target(e,year):
    title=clean_title(e.get("title"))
    region=str(e.get("region") or "")
    district=str(e.get("district") or "")
    location=" ".join(x for x in (region,district) if x and x!="지역 미확인")
    query=" ".join(x for x in (title,location,str(year)) if x)
    return {"title":title,"region":region,"district":district,"year":year,"query":query}

def iso_time(v):
    try:
        t=dt.datetime.fromisoformat(str(v).replace("Z","+00:00"))
        if t.tzinfo is None: return None
        return t.astimezone(dt.timezone.utc)
    except (TypeError,ValueError): return None

def fresh(group,days=MAX_AGE_DAYS):
    t=iso_time(group.get("fetched_at"))
    return bool(t and dt.timedelta(0)<=NOW-t<dt.timedelta(days=days))

def in_year(published,year):
    t=iso_time(published)
    return bool(t and t.astimezone(ZoneInfo("Asia/Seoul")).year==year)

def relevance(video,target):
    """Conservative match using venue/occasion title, location, and publication year.
    The API cannot certify the actual filming/visit date or first-hand status.
    """
    sn=video.get("snippet",{})
    p=sn.get("publishedAt","")
    if not in_year(p,target["year"]): return False
    name=normalize(target["title"])
    title=normalize(sn.get("title"))
    desc=normalize(sn.get("description"))
    # A title with a very short/ambiguous name must also mention location.
    region=normalize(target["region"])
    district=normalize(target["district"])
    loc=any(x and x!="지역미확인" and x in title+desc for x in (region,district))
    strong=len(name)>=5 and name in title
    # Exact venue title in description may be accepted only when location is also present.
    if len(name)<3: return False
    if not (strong or (name in title and loc) or (name in desc and loc and len(name)>=5)): return False
    # Exclude obvious unrelated promos, live announcements, and compilation ads.
    if any(x in title for x in ("티저","공식예고","예고편","광고모음","홍보영상","협찬광고","생중계예정","채용공고")): return False
    explicit_years=re.findall(r"(?:^|\D)(20\d{2})(?:\D|$)",str(sn.get("title","")))
    if explicit_years and str(target["year"]) not in explicit_years: return False
    return True

def serialize(video):
    sn=video.get("snippet",{})
    st=video.get("status",{})
    if st.get("privacyStatus")!="public" or not st.get("embeddable"): return None
    v=video.get("id")
    if not isinstance(v,str) or not VIDEO_ID.fullmatch(v): return None
    thumbs=sn.get("thumbnails",{})
    thumb=next((thumbs.get(k,{}).get("url") for k in ("high","medium","default") if thumbs.get(k,{}).get("url")),"")
    host=urllib.parse.urlsplit(thumb).hostname or ""
    if not (host=="i.ytimg.com" or host.endswith(".ytimg.com")): thumb=""
    try:
        views=int(video.get("statistics",{}).get("viewCount"))
    except (TypeError,ValueError): views=None
    return {"id":v,"title":str(sn.get("title",""))[:300],"channel":str(sn.get("channelTitle",""))[:150],"published_at":sn.get("publishedAt",""),"thumbnail":thumb,"views":max(0,views) if views is not None else None}

def fetch_group(e,year,key):
    t=target(e,year)
    start=dt.datetime(year,1,1,tzinfo=ZoneInfo("Asia/Seoul")).astimezone(dt.timezone.utc)
    end=dt.datetime(year+1,1,1,tzinfo=ZoneInfo("Asia/Seoul")).astimezone(dt.timezone.utc)
    STATUS["searches"]+=1
    response=fetch(API+"search",{"part":"snippet","type":"video","q":t["query"],"order":"viewCount","maxResults":15,"publishedAfter":start.isoformat().replace("+00:00","Z"),"publishedBefore":end.isoformat().replace("+00:00","Z"),"videoEmbeddable":"true","regionCode":"KR","relevanceLanguage":"ko"},key=key)
    ids=[]
    for item in response.get("items",[]):
        v=item.get("id",{}).get("videoId","")
        if VIDEO_ID.fullmatch(v) and v not in ids: ids.append(v)
    rows=[]
    if ids:
        results=fetch(API+"videos",{"part":"snippet,status,statistics","id":",".join(ids)},key=key)
        for v in results.get("items",[]):
            if relevance(v,t):
                record=serialize(v)
                if record: rows.append(record)
    rows.sort(key=lambda x:x["views"] if x["views"] is not None else -1,reverse=True)
    return {"year":year,"query":t["query"],"fetched_at":NOW.isoformat(),"videos":rows[:3]}

def read_local(path,name):
    try:
        v=json.loads(Path(path).read_text(encoding="utf-8"))
        return v[name] if isinstance(v.get(name),list) else []
    except (OSError,ValueError,KeyError,TypeError): return []

def load_previous():
    try:
        old=fetch(PREVIOUS,timeout=12)
        return old.get("records",{}) if isinstance(old.get("records"),dict) else {}
    except (APIError,AttributeError): return {}

def collect():
    es=read_local("data/events.json","events")
    ps=read_local("data/places.json","places")
    entries={}
    for e in es+ps:
        if isinstance(e,dict) and e.get("id") and e.get("title"):
            entries[str(e["id"])]=e
    old=load_previous()
    records={}
    todo=[]
    for eid,e in entries.items():
        for y in YEARS:
            k=str(y)
            old_entry=old.get(eid,{})
            group=old_entry.get(k,{}) if isinstance(old_entry,dict) else {}
            if not isinstance(group,dict): group={}
            # Protect against venue renamed or source ID reused.
            if group.get("query")!=target(e,y)["query"]: group={}
            if fresh(group):
                records.setdefault(eid,{})[k]=group
            if group and fresh(group,REFRESH_DAYS): continue
            # first new event groups, then new place groups, then oldest existing groups
            priority=(0 if not group and e.get("kind")=="event" else 1 if not group else 2,
                      group.get("fetched_at",""),eid,y)
            todo.append((priority,eid,e,y))
    todo.sort(key=lambda x:x[0])
    key=os.environ.get("YOUTUBE_API_KEY","").strip()
    if not key:
        STATUS["state"]="key_missing"
    else:
        STATUS["state"]="success"
        for _,eid,e,y in todo:
            if STATUS["searches"]>=MAX_SEARCHES: break
            try:
                rows=fetch_group(e,y,key)
                records.setdefault(eid,{})[str(y)]=rows
                STATUS["refreshed_groups"]+=1
            except APIError as exc:
                STATUS["state"]="partial"
                print("YouTube collection paused:",str(exc))
                break
            except Exception as exc:
                STATUS["state"]="partial"
                print("YouTube collector paused:",type(exc).__name__)
                break
    # Any stale metadata is removed even if the API or credential fails.
    STATUS["retained_groups"]=sum(1 for r in records.values() for g in r.values() if fresh(g) and g.get("fetched_at")!=NOW.isoformat())
    return {"updated_at":NOW.isoformat(),"status":STATUS,"records":records}

def main():
    OUT.parent.mkdir(parents=True,exist_ok=True)
    try:
        payload=collect()
    except Exception as exc:
        # Keep main site deployment independent from optional media collection.
        print("Optional media collection unavailable:",type(exc).__name__)
        payload={"updated_at":NOW.isoformat(),"status":{"state":"failed"},"records":{}}
    temp=OUT.with_suffix(".tmp")
    temp.write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    temp.replace(OUT)
    print("MEDIA SUMMARY",json.dumps(payload["status"],ensure_ascii=False))

if __name__=="__main__": main()
