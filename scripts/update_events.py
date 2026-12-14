import os
import json
import re
import hashlib
import urllib.request
import urllib.parse
import datetime as dt
from pathlib import Path

TODAY = dt.date.today()

def fetch_json(url, params, key):
    query = urllib.parse.urlencode({**params, "serviceKey": key})
    req = urllib.request.Request(
        url + "?" + query,
        headers={"User-Agent": "Harunolja/1.0", "Accept": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=60) as res:
        raw = res.read().decode("utf-8-sig")
    return json.loads(raw)

def extract_date_range(*values):
    """Parse explicit date ranges such as 2025. 8. 1. ~ 8. 3."""
    text = " ".join(str(v or "") for v in values)
    # Normalize separators while retaining date components.
    pattern = re.compile(
        r'(?:(20\d{2})\s*[./년-]\s*)?'
        r'(\d{1,2})\s*[./월-]\s*'
        r'(\d{1,2})\s*(?:일)?'
    )
    matches = list(pattern.finditer(text))
    dates = []
    inherited_year = None
    for m in matches:
        year = int(m.group(1)) if m.group(1) else inherited_year
        month, day = int(m.group(2)), int(m.group(3))
        if year is None:
            # A date without year is ambiguous; do not guess current year.
            continue
        inherited_year = year
        try:
            dates.append(dt.date(year, month, day))
        except ValueError:
            continue
    if not dates:
        return "", ""
    # For a single explicit date, treat it as both start and end.
    return dates[0].isoformat(), dates[-1].isoformat()

def future_status(start, end):
    if not end:
        return "unknown"
    try:
        end_date = dt.date.fromisoformat(end)
    except ValueError:
        return "unknown"
    return "active" if end_date >= TODAY else "expired"

def normalize_image(url):
    url = str(url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("/"):
        return "https://www.visitbusan.net" + url
    return url

def collect_busan():
    key = os.environ.get("BUSAN_API_KEY", "").strip()
    if not key:
        raise RuntimeError("BUSAN_API_KEY secret is missing")
    url = "https://apis.data.go.kr/6260000/FestivalService/getFestivalKr"
    data = fetch_json(url, {
        "numOfRows": 100,
        "pageNo": 1,
        "resultType": "json"
    }, key)

    root = data.get("getFestivalKr", data)
    header = root.get("header", {})
    code = str(header.get("code", header.get("resultCode", "")))
    if code and code != "00":
        raise RuntimeError(f"Busan API error {code}: {header}")

    rows = root.get("item", [])
    if isinstance(rows, dict):
        rows = [rows]

    output = []
    for x in rows or []:
        start, end = extract_date_range(
            x.get("USAGE_DAY"),
            x.get("USAGE_DAY_WEEK_AND_TIME")
        )
        status = future_status(start, end)
        output.append({
            "id": "busan-" + str(x.get("UC_SEQ", "")),
            "title": x.get("MAIN_TITLE", ""),
            "region": x.get("GUGUN_NM", ""),
            "place": x.get("MAIN_PLACE") or x.get("PLACE", ""),
            "address": " ".join(v for v in [x.get("ADDR1", ""), x.get("ADDR2", "")] if v),
            "start_date": start,
            "end_date": end,
            "period_text": x.get("USAGE_DAY_WEEK_AND_TIME") or x.get("USAGE_DAY", ""),
            "fee": x.get("USAGE_AMOUNT", "") or "확인 필요",
            "description": x.get("ITEMCNTNTS", ""),
            "website": x.get("HOMEPAGE_URL", ""),
            "phone": x.get("CNTCT_TEL", ""),
            "image": normalize_image(x.get("MAIN_IMG_NORMAL") or x.get("MAIN_IMG_THUMB")),
            "latitude": x.get("LAT", ""),
            "longitude": x.get("LNG", ""),
            "source": "부산광역시 부산축제정보",
            "date_status": status
        })
    return output

def flatten_items(data):
    found = []
    def walk(obj):
        if isinstance(obj, dict):
            if "fstvlNm" in obj:
                found.append(obj)
                return
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)
    walk(data)
    return found

def collect_national():
    key = os.environ.get("NATIONAL_FESTIVAL_API_KEY", "").strip()
    if not key:
        raise RuntimeError("NATIONAL_FESTIVAL_API_KEY secret is missing")

    url = "https://api.data.go.kr/openapi/tn_pubr_public_cltur_fstvl_api"
    all_rows = []
    page = 1
    while page <= 100:
        data = fetch_json(url, {
            "pageNo": page,
            "numOfRows": 1000,
            "type": "json"
        }, key)
        rows = flatten_items(data)
        if not rows:
            raise RuntimeError(
                "National API response did not contain fstvlNm records. "
                "Check the endpoint/response format in the API guide."
            )
        all_rows.extend(rows)
        if len(rows) < 1000:
            break
        page += 1

    output = []
    for x in all_rows:
        start, end = extract_date_range(
            x.get("fstvlStartDate"),
            x.get("fstvlEndDate")
        )
        status = future_status(start, end)
        address = x.get("rdnmadr") or x.get("lnmadr") or ""
        stable = "|".join([
            str(x.get("fstvlNm", "")), str(address), start, end
        ])
        ident = hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16]
        output.append({
            "id": "national-" + ident,
            "title": x.get("fstvlNm", ""),
            "region": x.get("ctprvnNm", "") or address,
            "place": x.get("opar", ""),
            "address": address,
            "start_date": start,
            "end_date": end,
            "period_text": f'{x.get("fstvlStartDate", "")} ~ {x.get("fstvlEndDate", "")}',
            "fee": "요금 정보는 주최 측 확인 필요",
            "description": x.get("fstvlCo", ""),
            "website": x.get("homepageUrl", ""),
            "phone": x.get("phoneNumber", ""),
            "image": "",
            "latitude": x.get("latitude", ""),
            "longitude": x.get("longitude", ""),
            "source": "전국문화축제표준데이터",
            "date_status": status
        })
    return output

def main():
    busan = collect_busan()
    national = collect_national()
    combined = busan + national

    # Only publish entries with an explicit, parseable end date that has not passed.
    # Unknown/recurring schedules are held back until a current date is verified.
    published = []
    seen = set()
    expired_count = 0
    unknown_count = 0

    for event in combined:
        status = event.get("date_status", "unknown")
        if status == "expired":
            expired_count += 1
            continue
        if status == "unknown":
            unknown_count += 1
            continue

        key = "|".join([
            str(event.get("title", "")).strip().lower(),
            str(event.get("place", "")).strip().lower(),
            str(event.get("start_date", "")),
            str(event.get("end_date", ""))
        ])
        if key in seen:
            continue
        seen.add(key)
        published.append(event)

    published.sort(key=lambda e: (e.get("start_date", ""), e.get("title", "")))

    Path("data").mkdir(exist_ok=True)
    payload = {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "count": len(published),
        "expired_excluded": expired_count,
        "unknown_date_held_back": unknown_count,
        "sources": [
            "부산광역시 부산축제정보",
            "전국문화축제표준데이터"
        ],
        "events": published
    }
    Path("data/events.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    print(
        f"Published: {len(published)} | "
        f"Expired excluded: {expired_count} | "
        f"Unknown dates held back: {unknown_count}"
    )

if __name__ == "__main__":
    main()
