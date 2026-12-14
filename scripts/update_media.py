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
MAX_DAILY_SEARCHES = 90  # default quota 100; reserve capacity for other/manual usage
POLICY_VERSION = 2
PACIFIC = ZoneInfo("America/Los_Angeles")
MAX_AGE_DAYS = 21
REFRESH_DAYS = 14
API = "https://www.googleapis.com/youtube/v3/"
PREVIOUS = "https://harunolja.github.io/data/media.json"
OUT = Path("public/data/media.json")
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
STATUS = {"state":"waiting","searches":0,"refreshed_groups":0,"retained_groups":0,"removed_unrelated":0,"daily_search_limit":MAX_DAILY_SEARCHES}

class APIError(Exception):
    pass

def fetch(url, params=None, timeout=18, key=None):
    params=dict(params or {})
    if key: params["key"]=key
    if params: url += "?" + urllib.parse.urlencode(params)
    req=urllib.request.Request(url,headers={"User-Agent":"Harunolja/6.1","Accept":"application/json"})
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
    return {"title":title,"region":region,"district":district,"year":year,"query":query,"kind":e.get("kind") or "event"}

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

# Generic title words cannot alone identify the venue/occasion.
GENERIC = {
    "축제","행사","공연","전시","문화","공원","마켓","페스티벌","체험",
    "관광","여행","랜드","시장","박물관","미술관","기념관","역사","센터",
    "공연장","페어","문화제","행사장","팝업","팝업스토어","기획전","관광지",
    "festival","event","park","museum","market","concert","exhibition"
}
NEWS_TITLE = (
    "논란","비리","수사","고발","의혹","문제점","사건사고","업체선정",
    "업체올해또선정","또선정","입찰","계약체결","예산안","보도자료",
    "기자회견","단독보도","뉴스데스크","뉴스특보","뉴스속보","속보",
    "긴급뉴스","뉴스투데이","뉴스룸","시사토론","인터뷰기자","채용공고"
)
PROMOTION = (
    "티저","예고편","공식예고","개최예고","홍보영상","광고모음",
    "협찬광고","생중계예정","참가자모집","참여자모집","이벤트당첨",
    "예약오픈","사전등록","사전예매","입장권판매"
)
FIELD_CUES = (
    "방문","후기","리뷰","현장","체험","구경","브이로그","다녀왔","다녀온",
    "여행","산책","걷기","야경","풍경","하이라이트","투어","나들이",
    "데이트","관람","즐기","전경","드론","영상스케치","스케치","직캠",
    "vlog","walk","tour","review","travel","highlight","sightseeing"
)
def title_tokens(s):
    return [normalize(x) for x in re.findall(r"[가-힣a-zA-Z0-9]+",str(s or "")) if len(normalize(x))>=2]

def news_or_promo(title, channel):
    title_norm=normalize(title)
    channel_norm=normalize(channel)
    if any(x in title_norm for x in NEWS_TITLE+PROMOTION): return True
    # Newsroom channels may show footage, but the service prioritizes sightseeing
    # and actual visit candidates rather than news reports.
    if re.search(r"뉴스|보도국|연합뉴스|신문|일보|뉴스통신|news|newspaper",channel_norm,re.I): return True
    if re.match(r"^(?:kbs|mbc|sbs|ytn|jtbc)(?:뉴스|news|보도)",channel_norm,re.I): return True
    if re.search(r"(?:^|[\[\(\s])(?:뉴스|속보|보도)(?:[\]\)\s:：]|$)",str(title),re.I): return True
    return False

def relevance(video,t):
    """Require event/location identity in the video TITLE, not just descriptions.
    Metadata can suggest field coverage, but cannot prove the filming date or
    whether the uploader actually visited. Do not present candidates as verified.
    """
    sn=video.get("snippet",{})
    raw_title=str(sn.get("title") or "")
    raw_channel=str(sn.get("channelTitle") or "")
    if not in_year(sn.get("publishedAt",""),t["year"]): return False
    if not raw_title or news_or_promo(raw_title,raw_channel): return False
    name=normalize(t["title"])
    title=normalize(raw_title)
    if len(name)<3: return False
    region=normalize(t["region"])
    district=normalize(t["district"])
    geo=[x for x in (region,district) if x and x!="지역미확인"]
    location=any(x in title for x in geo)
    # Accept contiguous title identity or all distinctive name words in the TITLE.
    # Example: "해운대 필수 데이트코스! 빛축제 리뷰" identifies "해운대 빛축제".
    tokens=title_tokens(t["title"])
    token_match=(
        len(tokens)>=2 and any(x not in GENERIC for x in tokens)
        and all(x in title for x in tokens)
        and ((len(name)>=5 and any(x not in GENERIC and len(x)>=3 for x in tokens)) or location)
    )
    exact=(name in title)
    if not (exact or token_match): return False
    if (len(name)<5 or name in GENERIC or all(x in GENERIC for x in tokens)) and not location:
        return False
    # A separate title that only mentions the target in its description is never accepted.
    explicit_years=re.findall(r"(?<!\d)(20\d{2})(?!\d)",raw_title)
    if explicit_years and str(t["year"]) not in explicit_years: return False
    # Require a clearly identifiable place/event plus either plausible visit-related
    # wording or an exact name. Short or split names require a visit-related clue.
    cues=any(x in title for x in FIELD_CUES)
    return bool((exact and len(name)>=5) or cues or (exact and location))

def cached_relevant(v,t):
    # V6 stored only public title/channel/publication metadata. This is enough
    # to reapply title-only selection without spending search quota.
    if not isinstance(v,dict) or not VIDEO_ID.fullmatch(str(v.get("id",""))): return False
    return relevance({"snippet":{"title":v.get("title",""),"channelTitle":v.get("channel",""),"publishedAt":v.get("published_at","")}},t)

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
    response=fetch(API+"search",{"part":"snippet","type":"video","q":t["query"],"order":"viewCount","maxResults":30,"publishedAfter":start.isoformat().replace("+00:00","Z"),"publishedBefore":end.isoformat().replace("+00:00","Z"),"videoEmbeddable":"true","regionCode":"KR","relevanceLanguage":"ko"},key=key)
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
    return {"year":year,"query":t["query"],"fetched_at":NOW.isoformat(),"policy_version":POLICY_VERSION,"videos":rows[:3]}

def read_local(path,name):
    try:
        v=json.loads(Path(path).read_text(encoding="utf-8"))
        return v[name] if isinstance(v.get(name),list) else []
    except (OSError,ValueError,KeyError,TypeError): return []

def load_previous():
    try:
        old=fetch(PREVIOUS,params={"_":int(NOW.timestamp())},timeout=12)
        return old if isinstance(old,dict) else {}
    except (APIError,AttributeError): return {}

def daily_used(previous):
    day=NOW.astimezone(PACIFIC).date().isoformat()
    q=previous.get("quota") or {}
    used=0
    try:
        if q.get("date")==day:
            used=int(q.get("search_used",0))
        else:
            # V6 had no quota counters: its last deployment recorded this run's
            # search attempts. Include those if the Pacific quota day is the same.
            ts=iso_time(previous.get("updated_at"))
            if ts and ts.astimezone(PACIFIC).date().isoformat()==day:
                used=int((previous.get("status") or {}).get("searches",0))
    except (AttributeError,TypeError,ValueError): used=0
    return day,max(0,used)

def collect():
    es=read_local("data/events.json","events")
    ps=read_local("data/places.json","places")
    entries={}
    for e in es+ps:
        if isinstance(e,dict) and e.get("id") and e.get("title"):
            entries[str(e["id"])]=e
    previous=load_previous()
    old=previous.get("records",{})
    if not isinstance(old,dict): old={}
    day,used=daily_used(previous)
    budget=min(MAX_SEARCHES,max(0,MAX_DAILY_SEARCHES-used))
    STATUS["searches_already_used"]=used
    STATUS["search_budget_this_run"]=budget
    records={}; todo=[]
    for eid,e in entries.items():
        for y in YEARS:
            k=str(y)
            t=target(e,y)
            old_entry=old.get(eid,{})
            group=old_entry.get(k,{}) if isinstance(old_entry,dict) else {}
            if not isinstance(group,dict) or group.get("query")!=t["query"] or not fresh(group):
                group={}
            # Immediately re-filter every cached group. Never leave bad V6 videos
            # visible for another 14 days merely because the cache is recent.
            migration=bool(group and group.get("policy_version")!=POLICY_VERSION)
            if group:
                before=group.get("videos",[])
                if not isinstance(before,list): before=[]
                kept=[x for x in before if cached_relevant(x,t)]
                STATUS["removed_unrelated"]+=len(before)-len(kept)
                group={**group,"videos":kept[:3],"policy_version":POLICY_VERSION}
                if migration and len(kept)<3: group["needs_refresh"]=True
                records.setdefault(eid,{})[k]=group
            needs_replacement=bool(group.get("needs_refresh"))
            if group and fresh(group,REFRESH_DAYS) and not needs_replacement:
                continue
            # Fill holes from the old filter first (the user may re-run on the
            # same quota day), then new events, new places, then stale groups.
            priority=(0 if needs_replacement else 1 if not group and e.get("kind")=="event" else 2 if not group else 3,
                      group.get("fetched_at",""),eid,y)
            todo.append((priority,eid,e,y))
    todo.sort(key=lambda x:x[0])
    key=os.environ.get("YOUTUBE_API_KEY","").strip()
    if not key:
        STATUS["state"]="key_missing"
    else:
        STATUS["state"]="success"
        for _,eid,e,y in todo:
            if STATUS["searches"]>=budget: break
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
    STATUS["retained_groups"]=sum(1 for r in records.values() for g in r.values() if fresh(g) and g.get("fetched_at")!=NOW.isoformat())
    STATUS["videos"]=sum(len(g.get("videos",[])) for r in records.values() for g in r.values())
    return {"updated_at":NOW.isoformat(),"status":STATUS,"quota":{"date":day,"search_used":used+STATUS["searches"]},"records":records}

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
