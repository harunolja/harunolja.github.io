import os
import json
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

API_KEY = os.environ["BUSAN_API_KEY"]

BASE_URL = "https://apis.data.go.kr/6260000/FestivalService/getFestivalKr"

events = {}
page = 1

while True:
    params = urllib.parse.urlencode({
        "serviceKey": API_KEY,
        "numOfRows": 100,
        "pageNo": page,
        "resultType": "json"
    })

    request = urllib.request.Request(
        BASE_URL + "?" + params,
        headers={"User-Agent": "Harunolja/1.0"}
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))

    result = data.get("getFestivalKr", {})
    header = result.get("header", {})

    code = str(header.get("code", ""))

    print("API CODE:", code)
    print("API MESSAGE:", header.get("message", ""))

    if code != "00":
        raise SystemExit("API request failed")

    items = result.get("item", [])

    if isinstance(items, dict):
        items = [items]

    if not items:
        break

    for item in items:
        event_id = str(item.get("UC_SEQ", ""))

        if not event_id:
            continue

        events[event_id] = {
            "id": event_id,
            "title": item.get("MAIN_TITLE", ""),
            "region": item.get("GUGUN_NM", ""),
            "latitude": item.get("LAT", ""),
            "longitude": item.get("LNG", ""),
            "place": item.get("MAIN_PLACE", ""),
            "address": item.get("ADDR1", ""),
            "phone": item.get("CNTCT_TEL", ""),
            "website": item.get("HOMEPAGE_URL", ""),
            "period": item.get("USAGE_DAY", ""),
            "time": item.get("USAGE_DAY_WEEK_AND_TIME", ""),
            "fee": item.get("USAGE_AMOUNT", "") or "확인 필요",
            "image": item.get("MAIN_IMG_NORMAL", ""),
            "thumbnail": item.get("MAIN_IMG_THUMB", ""),
            "description": item.get("ITEMCNTNTS", ""),
            "transport": item.get("TRFC_INFO", ""),
            "source": "부산광역시 부산축제정보"
        }

    total = int(result.get("totalCount", len(events)))

    if len(events) >= total or len(items) < 100:
        break

    page += 1

    if page > 100:
        raise SystemExit("Page limit reached")

if not events:
    raise SystemExit("No events collected")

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

print("================================")
print("SUCCESS: Busan events collected")
print("TOTAL:", len(events))
print("================================")
