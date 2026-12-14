import os
import json
import urllib.request
import urllib.parse
from pathlib import Path
from datetime import datetime, timezone

API_KEY = os.environ["BUSAN_API_KEY"]

URL = "https://apis.data.go.kr/6260000/FestivalService/getFestivalKr"


def find_data(obj, depth=0):
    if depth > 6:
        return None

    if isinstance(obj, dict):
        if "resultCode" in obj:
            return obj

        for value in obj.values():
            found = find_data(value, depth + 1)
            if found:
                return found

    return None


def get_items(obj):
    if isinstance(obj, dict):
        if "UC_SEQ" in obj:
            return [obj]

        for value in obj.values():
            found = get_items(value)
            if found:
                return found

    if isinstance(obj, list):
        return obj

    return []


all_events = {}
page = 1

while True:
    params = urllib.parse.urlencode({
        "serviceKey": API_KEY,
        "numOfRows": 100,
        "pageNo": page,
        "resultType": "json"
    })

    request = urllib.request.Request(
        URL + "?" + params,
        headers={"User-Agent": "Harunolja/1.0"}
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        raw = response.read().decode("utf-8")

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        print("API returned non-JSON data:")
        print(raw[:1000])
        raise SystemExit("JSON parsing failed")

    result = find_data(data)

    if not result:
        print("Unexpected API response structure.")
        print("Top-level keys:", list(data.keys()) if isinstance(data, dict) else type(data).__name__)
        print("Response preview:", json.dumps(data, ensure_ascii=False)[:1500])
        raise SystemExit("Cannot locate API resultCode")

    code = str(result.get("resultCode", ""))
    message = result.get("resultMsg", "")

    print("API result:", code, message)

    if code != "00":
        print("API error response:")
        print(json.dumps(result, ensure_ascii=False)[:1500])
        raise SystemExit("API request rejected")

    items = get_items(result)

    if not items:
        print("No event items found on page", page)
        break

    for item in items:
        event_id = str(item.get("UC_SEQ", ""))

        if not event_id:
            continue

        all_events[event_id] = {
            "id": event_id,
            "title": item.get("MAIN_TITLE", ""),
            "region": item.get("GUGUN_NM", ""),
            "place": item.get("MAIN_PLACE", ""),
            "address": item.get("ADDR1", ""),
            "period": item.get("USAGE_DAY", ""),
            "time": item.get("USAGE_DAY_WEEK_AND_TIME", ""),
            "fee": item.get("USAGE_AMOUNT", "") or "확인 필요",
            "description": item.get("ITEMCNTNTS", ""),
            "website": item.get("HOMEPAGE_URL", ""),
            "phone": item.get("CNTCT_TEL", ""),
            "image": item.get("MAIN_IMG_NORMAL", ""),
            "source": "부산광역시 부산축제정보"
        }

    total = int(result.get("totalCount", 0))

    if total == 0 or len(all_events) >= total:
        break

    page += 1

    if page > 100:
        raise SystemExit("Page limit reached")

if not all_events:
    raise SystemExit("No festival data collected")

Path("data").mkdir(exist_ok=True)

output = {
    "updated_at": datetime.now(timezone.utc).isoformat(),
    "count": len(all_events),
    "events": list(all_events.values())
}

Path("data/events.json").write_text(
    json.dumps(output, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print("Successfully collected:", len(all_events))
