import os, json, re, hashlib, urllib.request, urllib.parse
import datetime as dt
from pathlib import Path

TODAY = dt.date.today()

def api_get(url, params, key):
    query = urllib.parse.urlencode({**params, "serviceKey": key})
    req = urllib.request.Request(url + "?" + query, headers={
        "User-Agent": "Harunolja/1.1", "Accept": "application/json"
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode("utf-8-sig"))

def parse_date(value):
    s = str(value or "").strip()
    if not s:
        return None
    # Accept ISO and common Korean/period date formats, but only full explicit dates.
    m = re.search(r'(20\d{2})\s*[./년-]\s*(\d{1,2})\s*[./월-]\s*(\d{1,2})', s)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None

def date_quality(start, end):
    if not start or not end or end < start:
        return "invalid"
    # Common placeholder range used by some providers for a whole calendar year.
    if start.month == 1 and start.day == 1 and end.month == 12 and end.day == 31:
        return "placeholder"
    # A date span over 45 days is unlikely to be a discrete festival; hold for review.
    if (end - start).days > 45:
        return "long_range"
    if end < TODAY:
        return "expired"
    return "valid"

def absolute_image(value):
    s = str(value or "").strip()
    if not s:
        return ""
    if s.startswith("//"):
        return "https:" + s
    if s.startswith("/"):
        return "https://www.visitbusan.net" + s
    return s

def collect_busan():
    key = os.environ.get("BUSAN_API_KEY", "").strip()
    if not key:
        raise RuntimeError("BUSAN_API_KEY secret missing")
    data = api_get(
        "https://apis.data.go.kr/6260000/FestivalService/getFestivalKr",
        {"numOfRows": 100, "pageNo": 1, "resultType": "json"}, key
    )
    root = data.get("getFestivalKr", data)
    header = root.get("header", {})
    code = str(header.get("code", header.get("resultCode", "")))
    if code and code != "00":
        raise RuntimeError(f"Busan API error: {header}")
    rows = root.get("item", [])
    if isinstance(rows, dict):
        rows = [rows]
    result = []
    for x in rows or []:
        period = x.get("USAGE_DAY_WEEK_AND_TIME") or x.get("USAGE_DAY") or ""
        dates = re.findall(r'20\d{2}\s*[./년-]\s*\d{1,2}\s*[./월-]\s*\d{1,2}', str(period))
        start = parse_date(dates[0]) if dates else None
        end = parse_date(dates[-1]) if dates else None
        quality = date_quality(start, end)
        if quality != "valid":
            continue
        result.append({
            "id": "busan-" + str(x.get("UC_SEQ", "")),
            "title": x.get("MAIN_TITLE", ""),
            "region": x.get("GUGUN_NM", ""),
            "place": x.get("MAIN_PLACE") or x.get("PLACE", ""),
            "address": " ".join(v for v in [x.get("ADDR1", ""), x.get("ADDR2", "")] if v),
            "start_date": start.isoformat(), "end_date": end.isoformat(),
            "period_text": period,
            "fee": x.get("USAGE_AMOUNT", "") or "요금 확인 필요",
            "description": x.get("ITEMCNTNTS", ""),
            "website": x.get("HOMEPAGE_URL", ""),
            "phone": x.get("CNTCT_TEL", ""),
            "image": absolute_image(x.get("MAIN_IMG_NORMAL") or x.get("MAIN_IMG_THUMB")),
            "latitude": x.get("LAT", ""), "longitude": x.get("LNG", ""),
            "source": "부산광역시 부산축제정보", "date_status": "verified"
        })
    return result

def find_rows(obj, out):
    if isinstance(obj, dict):
        if "fstvlNm" in obj:
            out.append(obj)
        else:
            for v in obj.values():
                find_rows(v, out)
    elif isinstance(obj, list):
        for v in obj:
            find_rows(v, out)

def collect_national():
    key = os.environ.get("NATIONAL_FESTIVAL_API_KEY", "").strip()
    if not key:
        raise RuntimeError("NATIONAL_FESTIVAL_API_KEY secret missing")
    url = "https://api.data.go.kr/openapi/tn_pubr_public_cltur_fstvl_api"
    rows, page = [], 1
    while page <= 100:
        data = api_get(url, {"pageNo": page, "numOfRows": 1000, "type": "json"}, key)
        page_rows = []
        find_rows(data, page_rows)
        if not page_rows:
            raise RuntimeError("National API response contains no fstvlNm records")
        rows.extend(page_rows)
        if len(page_rows) < 1000:
            break
        page += 1

    result = []
    for x in rows:
        title = str(x.get("fstvlNm") or "").strip()
        start, end = parse_date(x.get("fstvlStartDate")), parse_date(x.get("fstvlEndDate"))
        quality = date_quality(start, end)
        # Never publish expired, missing, invalid, generic Jan-1-to-Dec-31,
        # or implausibly long placeholder ranges.
        if not title or quality != "valid":
            continue
        address = x.get("rdnmadr") or x.get("lnmadr") or ""
        identity = "|".join([title, str(x.get("opar", "")), start.isoformat(), end.isoformat(), str(address)])
        ident = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]
        result.append({
            "id": "national-" + ident, "title": title,
            "region": address, "place": x.get("opar", ""), "address": address,
            "start_date": start.isoformat(), "end_date": end.isoformat(),
            "period_text": f'{start.isoformat()} ~ {end.isoformat()}',
            "fee": "요금 확인 필요",
            "description": x.get("fstvlCo", ""),
            "website": x.get("homepageUrl", ""), "phone": x.get("phoneNumber", ""),
            "image": "", "latitude": x.get("latitude", ""), "longitude": x.get("longitude", ""),
            "source": "전국문화축제표준데이터",
            "reference_date": x.get("referenceDate", ""), "date_status": "verified"
        })
    return result

def main():
    busan, national = collect_busan(), collect_national()
    unique = {}
    for e in busan + national:
        k = "|".join([e["title"].strip().lower(), e["place"].strip().lower(),
                      e["start_date"], e["end_date"]])
        unique.setdefault(k, e)
    events = sorted(unique.values(), key=lambda e: (e["start_date"], e["title"]))
    payload = {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "count": len(events),
        "excluded_policy": "expired, missing/invalid dates, Jan 1-Dec 31 placeholders and date spans over 45 days excluded",
        "sources": ["부산광역시 부산축제정보", "전국문화축제표준데이터"],
        "events": events
    }
    Path("data").mkdir(exist_ok=True)
    Path("data/events.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Busan verified: {len(busan)} | National verified: {len(national)} | Published: {len(events)}")

if __name__ == "__main__":
    main()
