import os
import json
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

API_KEY = os.environ["BUSAN_API_KEY"]

BASE_URL = (
    "https://apis.data.go.kr/6260000/"
    "FestivalService/getFestivalKr"
)

events = {}
page = 1

while True:
    params = urllib.parse.urlencode({
        "serviceKey": urllib.parse.unquote(API_KEY),
        "pageNo": page,
        "numOfRows": 100,
        "resultType": "json"
    })

    try:
        with urllib.request.urlopen(
            BASE_URL + "?" + params,
            timeout=60
        ) as response:
            data = json.load(response)
    except Exception:
        raise SystemExit("API connection failed")

    result = data.get("getFestivalKr", data.get("response", {}))
    header = result.get("header", {})

    if str(header.get("resultCode")) != "00":
        raise SystemExit(f"API response error: code={header.get('resultCode')}, message={header.get('resultMsg')}")

    body = result.get("body", {})
    items = body.get("items", [])

    if isinstance(items, dict):
        items = items.get("item", [])

    if isinstance(items, dict):
        items = [items]

    if not isinstance(items, list):
        raise SystemExit("Unexpected data format")

    for item in items:
        event_id = str(item.get("UC_SEQ", ""))
        if not event_id:
            continue

        fee = item.get("USAGE_AMOUNT") or ""

        events[event_id] = {
            "id": event_id,
            "title": item.get("MAIN_TITLE", ""),
            "region": item.get("GUGUN_NM", ""),
            "place": item.get("MAIN_PLACE", ""),
            "address": item.get("ADDR1", ""),
            "period": item.get("USAGE_DAY", ""),
            "time": item.get("USAGE_DAY_WEEK_AND_TIME", ""),
            "fee": fee or "확인 필요",
            "description": item.get("ITEMCNTNTS", ""),
            "website": item.get("HOMEPAGE_URL", ""),
            "phone": item.get("CNTCT_TEL", ""),
            "source": "부산광역시 부산축제정보",
            "date_status": "공식 일정 확인 필요"
        }

    total = int(body.get("totalCount", 0))
    if len(events) >= total:
        break

    if not items or page >= 100:
        raise SystemExit("Incomplete API data")

    page += 1

if not events:
    raise SystemExit("No festival data received")

Path("data").mkdir(exist_ok=True)

output = {
    "updated_at": datetime.now(timezone.utc).isoformat(),
    "count": len(events),
    "events": list(events.values())
}

Path("data/events.json").write_text(
    json.dumps(output, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print(f"Collected {len(events)} festivals")
