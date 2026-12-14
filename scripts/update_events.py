import os
import json
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from datetime import datetime, timezone, date

def fetch_json(url, params, key):
    query = urllib.parse.urlencode({**params, "serviceKey": key})
    req = urllib.request.Request(
        url + "?" + query,
        headers={"User-Agent": "Harunolja/1.0", "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        raw = res.read().decode("utf-8-sig")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"_raw": raw[:3000]}

def flatten_items(data):
    """Handle common data.go.kr response shapes without assuming one wrapper."""
    found = []
    def walk(obj):
        if isinstance(obj, dict):
            if any(k in obj for k in ("fstvlNm", "UC_SEQ", "MAIN_TITLE")):
                found.append(obj)
                return
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    walk(data)
    return found

def find_total(data):
    if isinstance(data, dict):
        for k, v in data.items():
            if k.lower() in ("totalcount", "total_count") and str(v).isdigit():
                return int(v)
            n = find_total(v)
            if n is not None:
                return n
    elif isinstance(data, list):
        for v in data:
            n = find_total(v)
            if n is not None:
                return n
    return None

def norm_date(s):
    s = str(s or "").strip()
    for fmt in ("%Y-%m-%d", "%Y.%m.%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return ""

def is_current_or_future(start, end):
    today = date.today()
    s, e = norm_date(start), norm_date(end)
    if e:
        return date.fromisoformat(e) >= today
    if s:
        return date.fromisoformat(s) >= today
    return None  # unknown dates are not silently treated as current

def collect_busan():
    key = os.environ.get("BUSAN_API_KEY", "").strip()
    if not key:
        raise RuntimeError("BUSAN_API_KEY secret is missing")
    url = "https://apis.data.go.kr/6260000/FestivalService/getFestivalKr"
    data = fetch_json(url, {"numOfRows": 100, "pageNo": 1, "resultType": "json"}, key)
    root = data.get("getFestivalKr", data) if isinstance(data, dict) else {}
    header = root.get("header", {}) if isinstance(root, dict) else {}
    code = str(header.get("code", header.get("resultCode", "")))
    if code and code != "00":
        raise RuntimeError(f"Busan API error {code}: {header}")
    raw = root.get("item", [])
    if not raw:
        body = root.get("body", {})
        raw = body.get("items", {}).get("item", []) if isinstance(body, dict) else []
    if isinstance(raw, dict):
        raw = [raw]
    output = []
    for x in raw or []:
        output.append({
            "id": "busan-" + str(x.get("UC_SEQ", "")),
            "title": x.get("MAIN_TITLE", ""),
            "region": x.get("GUGUN_NM", ""),
            "place": x.get("MAIN_PLACE", x.get("PLACE", "")),
            "address": " ".join(z for z in [x.get("ADDR1", ""), x.get("ADDR2", "")] if z),
            "start_date": norm_date(x.get("USAGE_DAY", "")),
            "end_date": "",
            "period_text": x.get("USAGE_DAY_WEEK_AND_TIME", "") or x.get("USAGE_DAY", ""),
            "fee": x.get("USAGE_AMOUNT", "") or "확인 필요",
            "description": x.get("ITEMCNTNTS", ""),
            "website": x.get("HOMEPAGE_URL", ""),
            "phone": x.get("CNTCT_TEL", ""),
            "image": x.get("MAIN_IMG_NORMAL", ""),
            "latitude": x.get("LAT", ""),
            "longitude": x.get("LNG", ""),
            "source": "부산광역시 부산축제정보",
            "schedule_status": "공식 일정 확인 필요"
        })
    return output

def collect_national():
    key = os.environ.get("NATIONAL_FESTIVAL_API_KEY", "").strip()
    if not key:
        raise RuntimeError("NATIONAL_FESTIVAL_API_KEY secret is missing")
    # Current data.go.kr public-data endpoint and documented query fields.
    url = "https://api.data.go.kr/openapi/tn_pubr_public_cltur_fstvl_api"
    all_rows, page = [], 1
    while page <= 100:
        data = fetch_json(url, {"pageNo": page, "numOfRows": 1000, "type": "json"}, key)
        if "_raw" in data:
            raise RuntimeError("National API returned non-JSON: " + data["_raw"][:500])
        rows = flatten_items(data)
        if not rows:
            # Print response structure safely; never print service key.
            raise RuntimeError("Could not locate national festival rows. Response keys: " +
                               ", ".join(data.keys()) if isinstance(data, dict) else "Unexpected response")
        all_rows.extend(rows)
        total = find_total(data)
        if total is None or len(all_rows) >= total or len(rows) < 1000:
            break
        page += 1

    output = []
    seen = set()
    for x in all_rows:
        title = x.get("fstvlNm", "")
        start = norm_date(x.get("fstvlStartDate", ""))
        end = norm_date(x.get("fstvlEndDate", ""))
        address = x.get("rdnmadr") or x.get("lnmadr") or ""
        # Provider + title + dates + address forms a stable dedupe key.
        ident = "|".join([str(x.get("instt_code", "")), str(title), start, end, str(address)])
        if not title or ident in seen:
            continue
        seen.add(ident)
        output.append({
            "id": "national-" + str(abs(hash(ident))),
            "title": title,
            "region": address,
            "place": x.get("opar", ""),
            "address": address,
            "start_date": start,
            "end_date": end,
            "period_text": (str(x.get("fstvlStartDate", "")) + " ~ " +
                            str(x.get("fstvlEndDate", ""))).strip(" ~"),
            "fee": "공식 정보 확인",
            "description": x.get("fstvlCo", ""),
            "website": x.get("homepageUrl", ""),
            "phone": x.get("phoneNumber", ""),
            "image": "",
            "latitude": x.get("latitude", ""),
            "longitude": x.get("longitude", ""),
            "source": "전국문화축제표준데이터",
            "reference_date": x.get("referenceDate", ""),
            "schedule_status": "기간 확인됨" if start and end else "일정 확인 필요"
        })
    return output

def main():
    busan = collect_busan()
    national = collect_national()
    merged = {}
    for event in busan + national:
        # Keep source-specific IDs, but dedupe same title/place/date across sources.
        key = "|".join([
            str(event.get("title", "")).strip(),
            str(event.get("place", "")).strip(),
            str(event.get("start_date", "")).strip(),
            str(event.get("end_date", "")).strip()
        ]).lower()
        if key not in merged:
            merged[key] = event
        elif not merged[key].get("image") and event.get("image"):
            merged[key] = event

    events = list(merged.values())
    today = date.today()
    for event in events:
        start = event.get("start_date", "")
        end = event.get("end_date", "")
        event["is_current_or_future"] = is_current_or_future(start, end)
        event["date_note"] = (
            "종료" if end and date.fromisoformat(end) < today
            else "진행/예정" if event["is_current_or_future"] is True
            else "일정 재확인 필요"
        )

    Path("data").mkdir(exist_ok=True)
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(events),
        "sources": ["부산광역시 부산축제정보", "전국문화축제표준데이터"],
        "events": events
    }
    Path("data/events.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Busan: {len(busan)} | National: {len(national)} | Combined: {len(events)}")

if __name__ == "__main__":
    main()
