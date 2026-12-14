import os
import json
import re
import time
import hashlib
import urllib.request
import urllib.parse
import urllib.error
import datetime as dt
from pathlib import Path

TODAY = dt.date.today()
OUT = Path("data/events.json")

def request_json(url, params, key, attempts=4):
    # urlencode encodes the raw key safely; do not unquote it first.
    query = urllib.parse.urlencode({**params, "serviceKey": key})
    full_url = url + "?" + query
    last_error = None

    for attempt in range(attempts):
        try:
            req = urllib.request.Request(
                full_url,
                headers={
                    "User-Agent": "Mozilla/5.0 (compatible; Harunolja/1.0)",
                    "Accept": "application/json, text/plain, */*",
                    "Connection": "close"
                }
            )
            with urllib.request.urlopen(req, timeout=45) as response:
                raw = response.read().decode("utf-8-sig", errors="replace")
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                raise RuntimeError("API returned non-JSON response: " + raw[:800])

        except Exception as exc:
            last_error = exc
            print(f"Request attempt {attempt + 1}/{attempts} failed: {type(exc).__name__}: {exc}")
            if attempt < attempts - 1:
                time.sleep(3 * (attempt + 1))

    raise RuntimeError(f"API request failed after {attempts} attempts: {last_error}")

def get_nested(obj, keys, default=None):
    cur = obj
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur

def parse_date(value):
    text = str(value or "").strip()
    if not text:
        return None
    m = re.search(r"(20\d{2})\s*[./년-]\s*(\d{1,2})\s*[./월-]\s*(\d{1,2})", text)
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None

def extract_range(*values):
    text = " ".join(str(v or "") for v in values)
    matches = re.findall(r"20\d{2}\s*[./년-]\s*\d{1,2}\s*[./월-]\s*\d{1,2}", text)
    if not matches:
        return None, None
    dates = [parse_date(x) for x in matches]
    dates = [x for x in dates if x]
    if not dates:
        return None, None
    if len(dates) == 1:
        return dates[0], dates[0]
    return dates[0], dates[-1]

def valid_event_dates(start, end):
    if not start or not end or end < start:
        return False
    if start.month == 1 and start.day == 1 and end.month == 12 and end.day == 31:
        return False
    if end < TODAY:
        return False
    # Avoid placeholder "all year" and obviously malformed spans, but don't
    # discard legitimate long-running exhibitions/festivals solely by duration.
    if (end - start).days > 180:
        return False
    return True

def absolute_busan_image(value):
    value = str(value or "").strip()
    if not value:
        return ""
    if value.startswith("https://") or value.startswith("http://"):
        return value
    if value.startswith("//"):
        return "https:" + value
    if value.startswith("/"):
        return "https://www.visitbusan.net" + value
    return ""

def collect_busan():
    key = os.environ.get("BUSAN_API_KEY", "").strip()
    if not key:
        raise RuntimeError("BUSAN_API_KEY secret is missing")

    data = request_json(
        "https://apis.data.go.kr/6260000/FestivalService/getFestivalKr",
        {"numOfRows": 100, "pageNo": 1, "resultType": "json"},
        key
    )
    root = data.get("getFestivalKr", data) if isinstance(data, dict) else {}
    header = root.get("header", {}) if isinstance(root, dict) else {}
    code = str(header.get("code", header.get("resultCode", "")))
    if code and code != "00":
        raise RuntimeError(f"Busan API returned code {code}: {header}")

    rows = root.get("item", []) if isinstance(root, dict) else []
    if isinstance(rows, dict):
        rows = [rows]
    if not isinstance(rows, list):
        raise RuntimeError("Unexpected Busan API item format")

    output = []
    for item in rows:
        start, end = extract_range(
            item.get("USAGE_DAY"),
            item.get("USAGE_DAY_WEEK_AND_TIME")
        )
        if not valid_event_dates(start, end):
            continue

        output.append({
            "id": "busan-" + str(item.get("UC_SEQ", "")),
            "title": item.get("MAIN_TITLE", ""),
            "region": item.get("GUGUN_NM", ""),
            "place": item.get("MAIN_PLACE") or item.get("PLACE", ""),
            "address": " ".join(x for x in [item.get("ADDR1", ""), item.get("ADDR2", "")] if x),
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "period_text": item.get("USAGE_DAY_WEEK_AND_TIME") or item.get("USAGE_DAY", ""),
            "fee": item.get("USAGE_AMOUNT", "") or "요금 확인 필요",
            "description": item.get("ITEMCNTNTS", ""),
            "website": item.get("HOMEPAGE_URL", ""),
            "phone": item.get("CNTCT_TEL", ""),
            "image": absolute_busan_image(item.get("MAIN_IMG_NORMAL") or item.get("MAIN_IMG_THUMB")),
            "latitude": item.get("LAT", ""),
            "longitude": item.get("LNG", ""),
            "source": "부산광역시 부산축제정보",
            "date_status": "일정 확인됨"
        })
    return output

def find_records(obj, field, output):
    if isinstance(obj, dict):
        if field in obj:
            output.append(obj)
            return
        for value in obj.values():
            find_records(value, field, output)
    elif isinstance(obj, list):
        for value in obj:
            find_records(value, field, output)

def collect_national():
    key = os.environ.get("NATIONAL_FESTIVAL_API_KEY", "").strip()
    if not key:
        raise RuntimeError("NATIONAL_FESTIVAL_API_KEY secret is missing")

    url = "https://api.data.go.kr/openapi/tn_pubr_public_cltur_fstvl_api"
    output = []
    page = 1

    while page <= 100:
        data = request_json(
            url,
            {"pageNo": page, "numOfRows": 1000, "type": "json"},
            key
        )
        rows = []
        find_records(data, "fstvlNm", rows)
        if not rows:
            raise RuntimeError(
                "National API response did not contain fstvlNm records. "
                "Response keys: " + str(list(data.keys()) if isinstance(data, dict) else type(data))
            )

        for item in rows:
            title = str(item.get("fstvlNm") or "").strip()
            start = parse_date(item.get("fstvlStartDate"))
            end = parse_date(item.get("fstvlEndDate"))
            if not title or not valid_event_dates(start, end):
                continue

            address = item.get("rdnmadr") or item.get("lnmadr") or ""
            place = item.get("opar") or ""
            raw_id = "|".join([title, place, start.isoformat(), end.isoformat(), address])
            ident = hashlib.sha256(raw_id.encode("utf-8")).hexdigest()[:16]

            output.append({
                "id": "national-" + ident,
                "title": title,
                "region": address,
                "place": place,
                "address": address,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "period_text": f"{start.isoformat()} ~ {end.isoformat()}",
                "fee": "요금 확인 필요",
                "description": item.get("fstvlCo", ""),
                "website": item.get("homepageUrl", ""),
                "phone": item.get("phoneNumber", ""),
                "image": "",
                "latitude": item.get("latitude", ""),
                "longitude": item.get("longitude", ""),
                "source": "전국문화축제표준데이터",
                "reference_date": item.get("referenceDate", ""),
                "date_status": "일정 확인됨"
            })

        # The endpoint has a max page size of 1000. A short page ends pagination.
        if len(rows) < 1000:
            break
        page += 1

    return output

def load_previous():
    if not OUT.exists():
        return []
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        return data.get("events", []) if isinstance(data, dict) else []
    except Exception:
        return []

def main():
    previous = load_previous()
    fresh = []
    statuses = {}

    # Isolate sources: transient failure in one API must not erase valid data
    # from the other source or the last known, still-current records.
    for name, collector in (("busan", collect_busan), ("national", collect_national)):
        try:
            records = collector()
            fresh.extend(records)
            statuses[name] = f"success ({len(records)} valid events)"
            print(f"{name}: collected {len(records)} valid events")
        except Exception as exc:
            statuses[name] = f"failed ({type(exc).__name__}: {exc})"
            print(f"{name} source warning: {type(exc).__name__}: {exc}")

    if not fresh and not previous:
        raise RuntimeError("Both APIs failed and there is no previous event snapshot; refusing to publish empty data.")

    # Keep previous still-valid entries only for a source that failed this run.
    successful_sources = {
        "부산광역시 부산축제정보" if "success" in statuses.get("busan", "") else None,
        "전국문화축제표준데이터" if "success" in statuses.get("national", "") else None
    }
    for old in previous:
        source = old.get("source")
        if source in successful_sources:
            continue
        start = parse_date(old.get("start_date"))
        end = parse_date(old.get("end_date"))
        if valid_event_dates(start, end):
            fresh.append(old)

    deduped = {}
    for event in fresh:
        key = "|".join([
            str(event.get("title", "")).strip().lower(),
            str(event.get("place", "")).strip().lower(),
            str(event.get("start_date", "")),
            str(event.get("end_date", ""))
        ])
        deduped.setdefault(key, event)

    events = sorted(deduped.values(), key=lambda x: (x.get("start_date", ""), x.get("title", "")))
    payload = {
        "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "count": len(events),
        "sources": ["부산광역시 부산축제정보", "전국문화축제표준데이터"],
        "source_status": statuses,
        "events": events
    }

    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("======================================")
    print("Published valid events:", len(events))
    print("Source status:", json.dumps(statuses, ensure_ascii=False))
    print("======================================")

if __name__ == "__main__":
    main()
