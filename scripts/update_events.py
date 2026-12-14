"""Collect independent public sources, retain last good snapshot, and publish safe data."""
import datetime as dt
import hashlib
import html
import json
import os
import re
import time
import urllib.request
import urllib.parse
from pathlib import Path
from zoneinfo import ZoneInfo

TODAY = dt.datetime.now(ZoneInfo("Asia/Seoul")).date()
DATA = Path("data")
TOUR = "https://apis.data.go.kr/B551011/KorService2/"
PROVINCES = {1:"서울",2:"인천",3:"대전",4:"대구",5:"광주",6:"부산",7:"울산",8:"세종",31:"경기",32:"강원",33:"충북",34:"충남",35:"경북",36:"경남",37:"전북",38:"전남",39:"제주"}
ALIASES = {"서울":"서울","부산":"부산","인천":"인천","대구":"대구","대전":"대전","광주":"광주","울산":"울산","세종":"세종","경기도":"경기","강원":"강원","충청북":"충북","충청남":"충남","경상북":"경북","경상남":"경남","전라북":"전북","전북":"전북","전라남":"전남","제주":"제주"}
SOURCES = {"busan":"부산광역시 부산축제정보","national":"전국문화축제표준데이터","tour_event":"한국관광공사 TourAPI","tour_place":"한국관광공사 TourAPI"}
STATUS = {}
DETAIL_BUDGET = 110

def text(v):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]*>"," ",str(v or "")))).strip()

def safe_url(v):
    v=str(v or "").strip()
    # Some copied URLs arrive in Markdown link notation.
    m=re.fullmatch(r"\[(https?://[^\]]+)\]\(https?://[^)]+\)",v)
    if m: v=m.group(1)
    if v.startswith("//"): v="https:"+v
    return v if re.match(r"^https?://[^\s]+$",v,re.I) else ""

def image(v, busan=False):
    if busan and str(v or "").startswith("/upload"): v="https://www.visitbusan.net"+v
    return safe_url(v)

def key(name):
    v=os.environ.get(name,"").strip()
    if not v: raise RuntimeError(name+" missing")
    return urllib.parse.unquote(v)

def request_json(url, params, secret):
    query=urllib.parse.urlencode({**params,"serviceKey":secret})
    for i in range(3):
        try:
            req=urllib.request.Request(url+"?"+query,headers={"User-Agent":"Harunolja/5.0","Accept":"application/json","Connection":"close"})
            with urllib.request.urlopen(req,timeout=25) as r:
                return json.loads(r.read().decode("utf-8-sig"))
        except Exception as exc:
            # Never log a URL, API response body, or arbitrary exception message.
            print(f"{urllib.parse.urlsplit(url).path}: attempt {i+1}/3 failed ({type(exc).__name__})")
            if i==2: raise RuntimeError("API transport or JSON error") from None
            time.sleep(2*(i+1))

def parse_payload(data, wrapper="response"):
    if not isinstance(data,dict): raise RuntimeError("Unexpected response")
    root=data.get(wrapper)
    if not isinstance(root,dict): raise RuntimeError("API wrapper missing")
    h=root.get("header",{})
    if not isinstance(h,dict): raise RuntimeError("API header missing")
    code=str(h.get("resultCode",h.get("code","")))
    if code not in ("00","0","0000"): raise RuntimeError("API rejected request (code "+(code if re.fullmatch(r"\d{1,4}",code) else "unknown")+")")
    body=root.get("body",root)
    if not isinstance(body,dict): raise RuntimeError("API body missing")
    rows=body.get("items",body.get("item"))
    if isinstance(rows,dict): rows=rows.get("item",rows if "UC_SEQ" in rows or "contentid" in rows else None)
    if isinstance(rows,dict): rows=[rows]
    if rows is None or rows=="": rows=[]
    if not isinstance(rows,list) or any(not isinstance(x,dict) for x in rows): raise RuntimeError("Invalid records")
    total=body.get("totalCount",root.get("totalCount"))
    try: total=int(total)
    except (ValueError,TypeError): total=None
    return rows,total

def pages(url,params,secret,wrapper="response",size=100,limit=100,max_rows=None):
    result=[]; fingerprints=set()
    for page in range(1,limit+1):
        data=request_json(url,{**params,"numOfRows":size,"pageNo":page},secret)
        rows,total=parse_payload(data,wrapper)
        if not rows:
            if total is not None and len(result)<total: raise RuntimeError("Incomplete API pagination")
            if not result and total!=0: raise RuntimeError("Empty or unsupported API response")
            break
        fp=hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        if fp in fingerprints: raise RuntimeError("Repeated API page")
        fingerprints.add(fp); result.extend(rows)
        if max_rows and len(result)>=max_rows: return result[:max_rows]
        if total is not None and len(result)>=total: break
        if total is None and len(rows)<size: break
    else: raise RuntimeError("API page limit exceeded")
    return result

def date(v):
    s=str(v or "").strip()
    m=re.fullmatch(r"(20\d{2})[-./년\s]?(\d{1,2})[-./월\s]?(\d{1,2})[일.\s]*",s)
    if not m: return None
    try: return dt.date(*map(int,m.groups()))
    except ValueError: return None

def busan_range(v):
    s=text(v).replace("\\~","~")
    pattern=r"(20\d{2})\s*[./년-]\s*(\d{1,2})\s*[./월-]\s*(\d{1,2})\s*[일.]?"
    m=re.search(pattern,s)
    if not m: return None,None
    a=date("-".join(m.groups()))
    tail=s[m.end():].strip()
    if not tail: return a,a
    # Parse only an adjacent explicit range; never infer a year when absent at the start.
    n=re.match(r"\s*(?:~|∼|～|–|—|부터|-)\s*(?:(20\d{2})\s*[./년-]\s*)?(\d{1,2})\s*[./월-]\s*(\d{1,2})",tail)
    if n:
        y,mo,d=n.groups()
        b=date(f"{y or m.group(1)}-{mo}-{d}")
        return a,b
    if re.match(r"\s*(?:~|∼|～|–|—|부터|-)",tail): return None,None
    # Date followed by hours is safe as a single day.
    return (a,a) if re.match(r"^\s*(?:\([^)]*\))?\s*(?:\d{1,2}:\d{2}.*)?$",tail) else (None,None)

def valid(a,b):
    return bool(a and b and a<=b and b>=TODAY and not(a.month==1 and a.day==1 and b.month==12 and b.day==31 and a.year==b.year) and (b-a).days<=180)

def province(addr, fallback=""):
    s=text(addr)
    for prefix,label in ALIASES.items():
        if s.startswith(prefix): return label
    return fallback or "지역 미확인"

def district(addr):
    parts=text(addr).split()
    if len(parts)>=2 and re.search(r"[시군구]$",parts[1]):
        return parts[1]+(" "+parts[2] if len(parts)>2 and parts[2].endswith("구") else "")
    return ""

def num(v):
    try:
        a=float(v)
        return a if -180<=a<=180 else None
    except (TypeError,ValueError): return None

def fee_kind(v):
    s=re.sub(r"\s+","",text(v))
    if not s or re.search(r"확인|문의|미정",s): return "unknown"
    if re.search(r"무료|무상|^0원$",s):
        return "mixed" if re.search(r"유료|별도|일부|체험비|예약비|주차비|[1-9][\d,]*원",s) else "free"
    return "paid" if re.search(r"유료|[1-9][\d,]*원",s) else "unknown"

def make(id,title,addr,region,place,source,kind="event",**kw):
    out={"id":id,"title":text(title),"address":text(addr),"region":region,"district":district(addr),"place":text(place),"source":SOURCES[source],"source_id":source,"kind":kind,"fetched_date":TODAY.isoformat(),**kw}
    out["fee"]=text(out.get("fee")) or "요금 확인 필요"
    out["fee_kind"]=fee_kind(out["fee"])
    for f in ("website","image"): out[f]=safe_url(out.get(f))
    for f in ("latitude","longitude"): out[f]=num(out.get(f))
    return out

def collect_busan():
    rows=pages("https://apis.data.go.kr/6260000/FestivalService/getFestivalKr",{"resultType":"json"},key("BUSAN_API_KEY"),"getFestivalKr",100)
    output=[]
    for x in rows:
        period=x.get("USAGE_DAY_WEEK_AND_TIME") or x.get("USAGE_DAY")
        a,b=busan_range(period)
        if not valid(a,b) or not x.get("MAIN_TITLE"): continue
        addr=" ".join(text(x.get(f)) for f in ("ADDR1","ADDR2")).strip()
        e=make("busan-"+str(x["UC_SEQ"]),x["MAIN_TITLE"],addr,"부산",x.get("MAIN_PLACE") or x.get("PLACE"),"busan",
             start_date=a.isoformat(),end_date=b.isoformat(),period_text=text(period),fee=x.get("USAGE_AMOUNT"),description=text(x.get("ITEMCNTNTS")),transport=text(x.get("TRFC_INFO")),website=x.get("HOMEPAGE_URL"),phone=text(x.get("CNTCT_TEL")),image=image(x.get("MAIN_IMG_NORMAL"),True),latitude=x.get("LAT"),longitude=x.get("LNG"))
        e["district"]=text(x.get("GUGUN_NM")) or e["district"]
        output.append(e)
    return output

def collect_national():
    rows=pages("https://api.data.go.kr/openapi/tn_pubr_public_cltur_fstvl_api",{"type":"json"},key("NATIONAL_FESTIVAL_API_KEY"),size=1000)
    out=[]
    for x in rows:
        a,b=date(x.get("fstvlStartDate")),date(x.get("fstvlEndDate"))
        title=text(x.get("fstvlNm"))
        if not title or not valid(a,b): continue
        addr=text(x.get("rdnmadr") or x.get("lnmadr"))
        ident=hashlib.sha256((title+"|"+addr+"|"+str(a)+"|"+str(b)).encode()).hexdigest()[:18]
        out.append(make("national-"+ident,title,addr,province(addr),x.get("opar"),"national",start_date=a.isoformat(),end_date=b.isoformat(),description=text(x.get("fstvlCo")),website=x.get("homepageUrl"),phone=text(x.get("phoneNumber")),latitude=x.get("latitude"),longitude=x.get("longitude"),reference_date=x.get("referenceDate")))
    return out

def tour_params(**extra):
    return {"MobileOS":"ETC","MobileApp":"Harunolja","_type":"json",**extra}

def tour_record(x,kind,source):
    addr=" ".join(text(x.get(f)) for f in ("addr1","addr2")).strip()
    return make("tour-"+str(x["contentid"]),x.get("title"),addr,province(addr,PROVINCES.get(int(x.get("areacode") or 0),"")),x.get("addr1"),source,kind,content_id=str(x["contentid"]),content_type=str(x.get("contenttypeid") or ("15" if kind=="event" else "12")),image=x.get("firstimage") or x.get("firstimage2"),image_credit="ⓒ한국관광공사",latitude=x.get("mapy"),longitude=x.get("mapx"),phone=text(x.get("tel")))

def collect_tour_events():
    start=(TODAY-dt.timedelta(days=180)).strftime("%Y%m%d")
    end=(TODAY+dt.timedelta(days=365)).strftime("%Y%m%d")
    rows=pages(TOUR+"searchFestival2",tour_params(eventStartDate=start,eventEndDate=end),key("TOUR_API_KEY"),size=100)
    out=[]
    for x in rows:
        a,b=date(x.get("eventstartdate")),date(x.get("eventenddate"))
        if not valid(a,b) or not x.get("contentid") or not x.get("title"): continue
        e=tour_record(x,"event","tour_event")
        e.update(start_date=a.isoformat(),end_date=b.isoformat())
        out.append(e)
    return out

def collect_places():
    out=[]; secret=key("TOUR_API_KEY")
    # Intentionally capped initial directory: 30 tourist attractions + 12 cultural
    # facilities per province. Rotate/detail-enrich gradually within daily API quota.
    for area in PROVINCES:
        for typ,cap in ((12,30),(14,12)):
            rows=pages(TOUR+"areaBasedList2",tour_params(areaCode=area,contentTypeId=typ,arrange="A"),secret,size=cap,limit=2,max_rows=cap)
            for x in rows:
                if not x.get("contentid") or not x.get("title"): continue
                e=tour_record(x,"place","tour_place")
                e["category"]="문화시설" if typ==14 else "관광지"
                out.append(e)
    if not out: raise RuntimeError("No places returned")
    return list({e["id"]:e for e in out}.values())

def read(name,default):
    try: return json.loads((DATA/name).read_text(encoding="utf-8"))
    except (OSError,ValueError): return default

def write(name,payload):
    DATA.mkdir(exist_ok=True); p=DATA/name; tmp=p.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload,ensure_ascii=False,separators=(",",":")),encoding="utf-8"); tmp.replace(p)

def source_id(e):
    if e.get("source_id"): return e["source_id"]
    for k in ("busan","national"):
        if e.get("source")==SOURCES[k]: return k
    return ""

def still_valid(e):
    return valid(date(e.get("start_date")),date(e.get("end_date")))

def attempt(name,fn,previous,events=True):
    try:
        rows=fn()
        STATUS[name]={"state":"success","count":len(rows),"date":TODAY.isoformat()}
        print(name,"success",len(rows))
        return rows
    except Exception as exc:
        rows=[x for x in previous if source_id(x)==name and (not events or still_valid(x))]
        STATUS[name]={"state":"retained" if rows else "failed","count":len(rows)}
        print(name,"FAILED:",type(exc).__name__,"retained",len(rows))
        return rows

def enrich(events,places,previous):
    old={e["id"]:e for e in previous if e.get("id")}
    todo=[]
    fields=("description","website","parking","transport","hours","fee","phone","place","detail_date")
    for e in events+places:
        if not e.get("content_id"): continue
        o=old.get(e["id"],{})
        # Do not reuse event detail from a different year's event.
        if e["kind"]=="event" and (o.get("start_date"),o.get("end_date"))!=(e.get("start_date"),e.get("end_date")): o={}
        for f in fields:
            if o.get(f) and (f=="detail_date" or not e.get(f) or (f=="fee" and e.get("fee_kind")=="unknown")): e[f]=o[f]
        e["fee_kind"]=fee_kind(e.get("fee"))
        last=date(e.get("detail_date"))
        if not last or (TODAY-last).days>30: todo.append(e)
    # Keep failed/partial details optional; do not invalidate list collection.
    todo.sort(key=lambda e:(e.get("detail_date") or "",e["kind"]!="event",e.get("start_date",""),e["id"]))
    if not todo: return
    try: secret=key("TOUR_API_KEY")
    except RuntimeError: return
    completed=0
    for e in todo[:DETAIL_BUDGET//2]:
        try:
            param=tour_params(contentId=e["content_id"],contentTypeId=e["content_type"])
            r,_=parse_payload(request_json(TOUR+"detailIntro2",param,secret))
            if r:
                x=r[0]
                for dest,keys in {"parking":("parking","parkingculture","parkingleports","parkinglodging"),"hours":("usetime","usetimeculture","playtime","opentime"),"fee":("usetimefestival","usefee","usefeeculture","admissionfee"),"phone":("infocenter","infocenterculture","sponsor1tel"),"place":("eventplace",)}.items():
                    v=next((text(x.get(k)) for k in keys if text(x.get(k))),"")
                    if v: e[dest]=v
                e["fee_kind"]=fee_kind(e.get("fee"))
            r,_=parse_payload(request_json(TOUR+"detailCommon2",tour_params(contentId=e["content_id"]),secret))
            if r:
                x=r[0]; e["description"]=text(x.get("overview")) or e.get("description","")
                h=str(x.get("homepage") or "")
                m=re.search(r'href=["\'](https?://[^"\']+)',h,re.I)
                e["website"]=safe_url(html.unescape(m.group(1)) if m else h) or e.get("website","")
            e["detail_date"]=TODAY.isoformat(); completed+=1
        except Exception as exc:
            print("Tour detail interrupted:",type(exc).__name__); break
    print("Tour detail updates",completed)

def previous_year(d):
    try: return d.replace(year=d.year-1)
    except ValueError: return d.replace(year=d.year-1,day=28)

def collect_visitors():
    # Exactly one matching date from the previous year, not an event count or
    # annual unique total. Preserve distinct official categories.
    target=previous_year(TODAY)
    day=target.strftime("%Y%m%d")
    rows=pages("https://apis.data.go.kr/B551011/DataLabService/metcoRegnVisitrDDList",tour_params(startYmd=day,endYmd=day),key("VISITOR_API_KEY"),size=100)
    out={}
    for x in rows:
        reported=date(x.get("baseYmd"))
        if reported!=target: continue
        reg=province(x.get("areaNm"))
        category=text(x.get("touDivNm"))
        try: value=float(x["touNum"])
        except (TypeError,ValueError,KeyError): continue
        if reg=="지역 미확인" or not category or value<0 or value!=value: continue
        # Don't silently assign a combined administrative region to one province.
        if "통합" in text(x.get("areaNm")): continue
        out.setdefault(reg,{})[category]=round(value)
    if not out: raise RuntimeError("Requested visitor date missing")
    return {"date":target.isoformat(),"regions":out,"source":"한국관광공사 관광데이터랩","scope":"광역지역 일별 방문자 추정치 (축제 자체 방문객 아님)"}

def dedupe(events):
    # Prefer TourAPI (photo/detail) for matching region+normalized title+dates.
    unique={}
    for e in sorted(events,key=lambda x:{"tour_event":0,"busan":1,"national":2}.get(source_id(x),3)):
        if not still_valid(e): continue
        if e.get("region") not in PROVINCES.values(): e["region"]=province(e.get("address") or e.get("region"),"부산" if source_id(e)=="busan" else "")
        e["fee_kind"]=fee_kind(e.get("fee"))
        title=re.sub(r"[^0-9a-z가-힣]","",text(e.get("title")).lower())
        k=(e.get("region"),title,e.get("start_date"),e.get("end_date"))
        if k not in unique: unique[k]=e
        else:
            primary=unique[k]
            for f in ("image","description","parking","transport","website","phone","address","place"):
                if not primary.get(f) and e.get(f): primary[f]=e[f]
            if primary.get("fee_kind")=="unknown" and e.get("fee_kind") not in (None,"unknown"):
                primary["fee"],primary["fee_kind"]=e["fee"],e["fee_kind"]
    return sorted(unique.values(),key=lambda e:(e.get("start_date",""),e.get("title","")))

def main():
    oe=read("events.json",{}).get("events",[])
    op=read("places.json",{}).get("places",[])
    ov=read("visitors.json",{})
    es=[]
    for name,fn in (("busan",collect_busan),("national",collect_national),("tour_event",collect_tour_events)):
        es+=attempt(name,fn,oe)
    ps=attempt("tour_place",collect_places,op,False)
    if not any(v["state"]=="success" for v in STATUS.values()) and not es and not ps:
        raise SystemExit("All event/place sources failed with no reusable data")
    es=dedupe(es)
    enrich(es,ps,oe+op)
    try:
        visitors=collect_visitors()
        STATUS["visitor"]={"state":"success","date":visitors["date"]}
    except Exception as exc:
        visitors=ov
        STATUS["visitor"]={"state":"retained" if ov.get("regions") else "failed"}
        print("visitor FAILED",type(exc).__name__)
    now=dt.datetime.now(dt.timezone.utc).isoformat()
    write("events.json",{"updated_at":now,"count":len(es),"source_status":STATUS,"events":es})
    write("places.json",{"updated_at":now,"count":len(ps),"source_status":STATUS,"places":ps})
    write("visitors.json",visitors)
    print("SUMMARY",json.dumps({"events":len(es),"places":len(ps),"sources":STATUS},ensure_ascii=False))

if __name__=="__main__": main()
