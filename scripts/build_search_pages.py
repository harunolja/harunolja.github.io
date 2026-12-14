#!/usr/bin/env python3
"""Build crawlable public pages from already collected Harunolja data; no API calls."""
import argparse
import datetime as dt
import html
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo
import xml.etree.ElementTree as ET

REGIONS = dict(zip(
    "서울 인천 경기 강원 대전 세종 충북 충남 대구 경북 부산 울산 경남 광주 전북 전남 제주".split(),
    "seoul incheon gyeonggi gangwon daejeon sejong chungbuk chungnam daegu gyeongbuk busan ulsan gyeongnam gwangju jeonbuk jeonnam jeju".split()))
ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
CSS = """
:root{color-scheme:light;--ink:#203c34;--accent:#17684e;--muted:#62746c;--line:#dce6d9}
*{box-sizing:border-box}body{margin:0;background:#f7f9f5;color:var(--ink);font:16px/1.65 system-ui,-apple-system,'Noto Sans KR',sans-serif}
a{color:var(--accent)}header{background:white;border-bottom:1px solid var(--line)}.wrap{max-width:970px;margin:auto;padding:0 22px}
.head{display:flex;align-items:center;justify-content:space-between;gap:14px;min-height:68px}.logo{font-size:25px;font-weight:900;letter-spacing:-1.5px;text-decoration:none}.logo span{color:#93b75e}
main{padding:28px 0 55px}h1{margin:12px 0;font-size:clamp(27px,5vw,43px);line-height:1.2;letter-spacing:-1.5px;overflow-wrap:anywhere}h2{font-size:22px;margin:0 0 13px;letter-spacing:-.5px}
h3{font-size:17px;margin:0 0 5px}p{margin:8px 0 13px;overflow-wrap:anywhere}figure{margin:18px 0}figure img{width:100%;max-height:440px;object-fit:contain;border-radius:16px;background:#e8efe4}figcaption,.meta{font-size:13px;color:var(--muted)}
.panel{background:white;border:1px solid var(--line);border-radius:17px;padding:22px;margin:14px 0}.tags,.links{display:flex;align-items:center;gap:8px;flex-wrap:wrap}.tag{background:#e4efd9;color:#345543;border-radius:7px;padding:3px 9px;font-size:13px;font-weight:700}
.btn{display:inline-block;padding:11px 15px;border-radius:10px;border:1px solid #cfded0;text-decoration:none;font-weight:700;background:white;color:var(--accent)}.primary{background:var(--accent);color:white;border-color:var(--accent)}
dl{display:grid;grid-template-columns:130px 1fr;gap:8px 12px;margin:0}dt{font-size:14px;color:var(--muted)}dd{margin:0;white-space:pre-line;overflow-wrap:anywhere}.description{white-space:pre-line}
.list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.item{display:block;border:1px solid var(--line);background:white;border-radius:13px;padding:15px;text-decoration:none;color:var(--ink);overflow-wrap:anywhere}.item:hover{text-decoration:underline}.item .meta{display:block}nav{font-size:14px}footer{border-top:1px solid var(--line);padding:25px 0;color:var(--muted);font-size:13px}
@media(max-width:600px){.wrap{padding:0 15px}.panel{padding:16px}.list{grid-template-columns:1fr}dl{grid-template-columns:92px 1fr}.head{min-height:58px}.head .btn{font-size:12px;padding:8px 10px}}
"""


def txt(v):
    return str(v).strip() if isinstance(v, (str, int, float)) else ""


def esc(v):
    return html.escape(txt(v), quote=True)


def safe_link(v):
    v = txt(v)
    try:
        p = urlsplit(v)
        if p.scheme in ("https", "http") and p.hostname and not p.username and not p.password and not re.search(r"[\x00-\x20\x7f]", v):
            return v
    except ValueError:
        pass
    return ""


def day(v):
    try:
        s = txt(v)
        return dt.date.fromisoformat(s) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else None
    except ValueError:
        return None


def load(path, key):
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get(key) if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError(f"Missing {key} array in {path}")
    return rows


def active(e, today):
    if e["kind"] == "place":
        return True
    a, b = day(e.get("start_date")), day(e.get("end_date"))
    return bool(a and b and a <= b and b >= today and not (
        a.year == b.year and (a.month, a.day, b.month, b.day) == (1, 1, 12, 31)))


def known(v):
    s = txt(v)
    return bool(s and s not in ("-", "없음", "미정", "확인 필요", "정보 없음", "요금 확인 필요", "지역 미확인", "공식 정보 확인 필요"))


def indexable(e):
    # Require a region, traceable source, street/local address and useful visit facts.
    useful = len(txt(e.get("description"))) >= 40 or any(
        known(e.get(k)) for k in ("hours", "parking", "transport", "phone")) or bool(safe_link(e.get("website")))
    complete = bool(e.get("region") in REGIONS and known(e.get("source")) and len(txt(e.get("address"))) >= 5)
    if e["kind"] == "event":
        return complete and (useful or e.get("fee_kind") in ("free", "paid", "mixed"))
    return complete and useful


def path(e):
    return "/detail/" + e["id"] + "/"


def period(e):
    if e["kind"] == "event":
        return e["start_date"] if e["start_date"] == e["end_date"] else e["start_date"] + " ~ " + e["end_date"]
    return txt(e.get("category")) or "가볼 만한 곳"


def words(e):
    return "축제·행사" if e["kind"] == "event" else "가볼 만한 곳"


def anchor(url, label, external=False, primary=False):
    return f'<a class="btn{" primary" if primary else ""}" href="{esc(url)}"{" target=\"_blank\" rel=\"noopener noreferrer\"" if external else ""}>{esc(label)}</a>'


def group(title, content):
    return f'<section class="panel"><h2>{esc(title)}</h2>{content}</section>' if content else ""


def shell(title, description, canonical, content, indexed=True, img="", schema=None):
    structured = ""
    if schema and indexed:
        encoded = json.dumps(schema, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        structured = f'<script type="application/ld+json">{encoded}</script>'
    return f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)}</title><meta name="description" content="{esc(description[:155])}">
<link rel="canonical" href="{esc(canonical)}">
<meta name="robots" content="{'index,follow' if indexed else 'noindex,follow'}">
<meta name="theme-color" content="#17684e"><meta property="og:type" content="website">
<meta property="og:title" content="{esc(title)}"><meta property="og:description" content="{esc(description[:155])}">
<meta property="og:url" content="{esc(canonical)}">{f'<meta property="og:image" content="{esc(img)}">' if img else ""}
{structured}<style>{CSS}</style><script defer src="/analytics.js"></script></head><body>
<header><div class="wrap head"><a class="logo" href="/">하루놀자<span>.</span></a>{anchor("/", "전국 나들이 찾기")}</div></header>
<main><div class="wrap">{content}</div></main>
<footer><div class="wrap"><a href="/">하루놀자</a> · <a href="https://www.data.go.kr/" rel="noopener noreferrer">공공데이터포털</a> · <a href="/privacy/">통계 수집 안내</a>
<p>공공데이터에 기반한 방문 정보입니다. 일정·요금·운영시간은 변경될 수 있으므로 공식 안내를 확인해 주세요.</p></div></footer></body></html>"""


def listing(e):
    return f'<a class="item" href="{path(e)}"><h3>{esc(e["title"])}</h3><span class="meta">{esc(period(e))} · {esc(e.get("district") or e.get("region"))}</span><span class="meta">{esc(e.get("address"))}</span></a>'


def detail(e, base, rows, today, trip):
    title = e["title"]
    region = txt(e.get("region"))
    start = f'{title} | {region} {words(e)} | 하루놀자'
    address = txt(e.get("address"))
    desc = " · ".join(dict.fromkeys(x for x in (title, region, period(e), address, txt(e.get("fee")), "교통·주차·나들이 코스") if x))
    photo = safe_link(e.get("image"))
    web = safe_link(e.get("website"))
    full_search = " ".join(dict.fromkeys(x for x in (title, address) if x))
    q = quote(full_search, safe="")
    interactive = "/?id=" + quote(e["id"], safe="")
    region_path = "/region/" + REGIONS[region] + "/" if region in REGIONS else "/"
    tags = [region, words(e)]
    if e.get("fee_kind") in ("free", "mixed", "paid"):
        tags.append({"free":"무료", "mixed":"일부 유료", "paid":"유료"}[e["fee_kind"]])
    content = f'<nav><a href="/">홈</a> / <a href="{region_path}">{esc(region or "전국")}</a></nav><div class="tags" style="margin-top:18px">' + "".join(f'<span class="tag">{esc(t)}</span>' for t in tags if t) + f'</div><h1>{esc(title)}</h1><p class="meta">{esc(period(e))}</p>'
    content += '<div class="links">' + anchor(interactive, "상세 정보·하루 코스 만들기", primary=True) + anchor("https://map.naver.com/p/search/" + q, "지도 보기", external=True) + (anchor(web, "제공된 홈페이지", external=True) if web else "") + '</div>'
    if photo:
        credit = txt(e.get("image_credit") or e.get("source") or "제공기관")
        content += f'<figure><img src="{esc(photo)}" alt="{esc(title)}" decoding="async"><figcaption>사진: {esc(credit)}</figcaption></figure>'
    values = [("행사 일정" if e["kind"] == "event" else "분류", period(e)), ("장소", e.get("place")), ("주소", address), ("입장·이용료", e.get("fee") or "공식 정보 확인 필요"), ("운영시간", e.get("hours")), ("전화", e.get("phone"))]
    content += group("방문 정보", "<dl>" + "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k,v in values if known(v)) + "</dl>")
    if known(e.get("description")):
        content += group("장소 소개", f'<p class="description">{esc(e["description"])}</p><p class="meta">소개 자료: {esc(e.get("source"))}</p>')
    transport = f'<p class="description">{esc(e["transport"])}</p>' if known(e.get("transport")) else ""
    transport += '<div class="links">' + anchor("https://www.google.com/maps/dir/?api=1&destination=" + q, "현재 위치에서 길찾기", external=True) + anchor("https://map.naver.com/p/search/" + quote((address or title) + " 주차장", safe=""), "주변 주차장 지도", external=True) + "</div>"
    if known(e.get("parking")):
        transport += f'<p class="description"><strong>제공된 주차 안내</strong><br>{esc(e["parking"])}</p>'
    rec = trip.get(e["id"], {})
    parking = rec.get("parking", {}) if isinstance(rec, dict) else {}
    if isinstance(parking, dict):
        d = day(parking.get("date"))
        points = parking.get("points")
        if d and 0 <= (today-d).days <= 30 and isinstance(points, list):
            valid_points = [x for x in points if isinstance(x, dict) and known(x.get("title"))][:5]
            if valid_points:
                transport += '<h3 style="margin-top:16px">수집된 주변 주차장</h3><ul>' + "".join(f'<li>{esc(x["title"])}{(" · "+esc(x.get("address"))) if x.get("address") else ""}</li>' for x in valid_points) + f'</ul><p class="meta">전국 주차장 정보 · 수집일 {d.isoformat()} · 실시간 빈자리 정보 아님</p>'
    content += group("교통·주차", transport)
    reviews = '<div class="links">' + anchor("https://www.youtube.com/results?search_query=" + quote(title + " 방문 후기", safe=""), "YouTube 후기 찾기", external=True) + anchor("https://search.naver.com/search.naver?where=blog&query=" + quote(title + " 방문 후기", safe=""), "네이버 방문 후기", external=True) + anchor(interactive, "영상·지역 방문 통계·날씨 보기") + '</div><p class="meta">검색 결과의 방문일·행사 연도는 원본에서 확인하세요.</p>'
    content += group("방문 후기와 추가 정보", reviews)
    similar = [x for x in rows if x["id"] != e["id"] and x.get("region") == region and indexable(x)]
    similar.sort(key=lambda x:(x.get("district") != e.get("district"), x["kind"] != e["kind"], x["title"]))
    if similar:
        content += group(f"{region}의 다른 나들이", '<div class="list">' + "".join(listing(x) for x in similar[:6]) + '</div>' + anchor(region_path, f"{region} 전체 보기"))
    content += f'<p class="meta">정보 출처: {esc(e.get("source") or "공공데이터")} · 수집일: {esc(e.get("fetched_date") or "확인 필요")}</p>'
    # Use general Place schema for attractions. For events use Event only when
    # an actual named physical venue and address are supplied, not a guessed venue.
    schema = None
    if e["kind"] == "place" and indexable(e):
        schema = {"@context":"https://schema.org","@type":"Place","name":title,"address":address,"url":base+path(e)}
    elif e["kind"] == "event" and indexable(e) and known(e.get("place")) and txt(e.get("place")) != address:
        schema = {"@context":"https://schema.org","@type":"Event","name":title,"startDate":e["start_date"],"endDate":e["end_date"],"location":{"@type":"Place","name":txt(e["place"]),"address":{"@type":"PostalAddress","streetAddress":address,"addressCountry":"KR"}},"url":base+path(e)}
        if e.get("fee_kind") == "free":
            schema["isAccessibleForFree"] = True
    if schema and photo:
        schema["image"] = photo
    return shell(start, desc, base+path(e), content, indexable(e), photo, schema)


def write(out, rel, content):
    target = out / rel.lstrip("/")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public", type=Path, default=Path("public"))
    parser.add_argument("--today", type=dt.date.fromisoformat, default=dt.datetime.now(ZoneInfo("Asia/Seoul")).date())
    args = parser.parse_args()
    out, today = args.public, args.today
    base = (os.environ.get("HARUNOLJA_SITE_URL") or "https://harunolja.github.io").rstrip("/")
    p = urlsplit(base)
    if not (p.scheme == "https" and p.hostname and not p.path and not p.query and not p.fragment and not p.username and not p.password):
        raise ValueError("HARUNOLJA_SITE_URL must be an HTTPS origin")
    rows = {}
    skipped = 0
    for filename, key, kind in (("events.json","events","event"), ("places.json","places","place")):
        for raw in load(out/"data"/filename, key):
            if not isinstance(raw, dict):
                skipped += 1
                continue
            e = {**raw, "id":txt(raw.get("id")), "title":txt(raw.get("title")), "kind":kind}
            if not ID.fullmatch(e["id"]) or not e["title"] or not active(e,today) or e["id"] in rows:
                skipped += 1
                continue
            rows[e["id"]] = e
    rows = list(rows.values())
    try:
        trip = json.loads((out/"data/trip.json").read_text(encoding="utf-8")).get("records", {})
        if not isinstance(trip, dict): trip = {}
    except (ValueError, OSError, AttributeError):
        trip = {}
    canonical = [base+"/"]
    indexed = 0
    for e in rows:
        write(out, path(e)+"index.html", detail(e,base,rows,today,trip))
        if indexable(e):
            canonical.append(base+path(e))
            indexed += 1
    region_links = []
    for region, slug in REGIONS.items():
        local = [e for e in rows if e.get("region") == region]
        if not local:
            continue
        rel = "/region/"+slug+"/"
        region_links.append(f'<a href="{rel}">{esc(region)} <small>({len(local)})</small></a>')
        content = f'<nav><a href="/">홈</a> / {esc(region)}</nav><h1>{esc(region)} 축제와 가볼 만한 곳</h1><p class="meta">{today.isoformat()} 기준으로 수집된 {len(local)}개 정보</p>'
        for kind,label in (("event","진행 중·예정 행사"),("place","가볼 만한 곳")):
            selection = [e for e in local if e["kind"] == kind]
            selection.sort(key=lambda e:(e.get("start_date",""),e["title"]))
            if selection:
                content += group(label, '<div class="list">' + "".join(listing(e) for e in selection) + '</div>')
        qualified = sum(indexable(e) for e in local) >= 3
        write(out, rel+"index.html", shell(f"{region} 축제·가볼 만한 곳 | 하루놀자", f"{region}에서 진행 중이거나 예정된 행사와 관광지를 찾고, 방문 일정과 교통 정보를 확인하세요.", base+rel, content, qualified))
        if qualified: canonical.append(base+rel)
    # Add ordinary HTML links for crawlers and visitors without JavaScript.
    root = out/"index.html"
    src = root.read_text(encoding="utf-8")
    if "<!-- HARUNOLJA_SEARCH_LINKS -->" not in src or "<!-- HARUNOLJA_VERIFICATION -->" not in src:
        raise ValueError("Install matching V8 index.html before enabling this workflow")
    links = '<section class="search-regions"><h2>지역별 나들이</h2><nav aria-label="지역별 나들이" class="region-links">'+ "".join(region_links) +'</nav></section>' if region_links else ""
    src = src.replace("<!-- HARUNOLJA_SEARCH_LINKS -->", links)
    verification = []
    for key, name in (("GOOGLE_SITE_VERIFICATION","google-site-verification"),("NAVER_SITE_VERIFICATION","naver-site-verification")):
        token = os.environ.get(key,"").strip()
        if token and re.fullmatch(r"[A-Za-z0-9_-]{8,200}",token):
            verification.append(f'<meta name="{name}" content="{esc(token)}">')
        elif token:
            print(f"WARNING: ignored invalid {key} token format")
    src = src.replace("<!-- HARUNOLJA_VERIFICATION -->", "\n".join(verification))
    src = src.replace('https://harunolja.github.io/',base+'/')
    # Build the optional analytics helper and privacy notice with every deployment.
    helper = Path(__file__).resolve().parent.parent / "analytics.js"
    if not helper.is_file():
        raise ValueError("Install the V10 analytics.js file at the repository root first")
    shutil.copyfile(helper, out/"analytics.js")
    if '<script defer src="/analytics.js"></script>' not in src:
        src = src.replace("</head>", '<script defer src="/analytics.js"></script></head>', 1)
    privacy = """<h1>방문 통계 수집 안내</h1>
<section class="panel"><h2>선택적 방문 통계</h2><p>하루놀자는 서비스 개선을 위해 동의한 방문자의 방문 페이지, 행사·관광지 상세 조회, 코스 생성과 일반 이용 통계를 Google 애널리틱스 4로 측정합니다. 동의하기 전에는 분석 태그를 불러오지 않습니다. 거부해도 검색·지도·추천 등 모든 기능을 이용할 수 있습니다.</p><p>브라우저·기기 정보, 대략적인 지역 정보, 방문 시간, 유입 경로와 쿠키 식별자 등은 Google의 분석 처리에 사용될 수 있습니다. 하루놀자는 분석 태그에 검색어, 사용자의 정확한 위치 좌표, 예산 입력값, 사용자 계정 식별자를 직접 보내지 않도록 설정했습니다. Google 신호와 광고 개인 맞춤 설정은 비활성화했습니다.</p></section>
<section class="panel"><h2>선택 변경과 쿠키</h2><p>동의 또는 거부 선택은 이 브라우저에서 최대 180일 동안 유효합니다. 분석 쿠키 만료 기간은 최대 30일로 설정했습니다. 아래 버튼 또는 모든 페이지 하단의 '통계 수집 설정'에서 언제든 동의를 철회할 수 있습니다. 철회 이후 분석 전송을 중단하고 이 사이트에 생성된 분석 쿠키의 삭제를 시도합니다. 이미 수집된 통계까지 소급 삭제되는 것은 아닙니다.</p><button class="btn" type="button" data-haru-consent-settings>통계 수집 설정 변경</button></section>
<section class="panel"><h2>Google의 데이터 처리</h2><p>동의할 경우 브라우저에서 Google의 분석 서비스로 정보가 전송됩니다. 자세한 처리 및 보존과 이용자 선택권은 Google의 안내를 확인해 주세요.</p><div class="links"><a class="btn" href="https://policies.google.com/privacy?hl=ko" target="_blank" rel="noopener noreferrer">Google 개인정보처리방침</a><a class="btn" href="https://policies.google.com/technologies/partner-sites?hl=ko" target="_blank" rel="noopener noreferrer">Google 서비스의 데이터 사용</a></div><p class="meta">이 페이지는 현재 통계 수집 기능에 관한 안내입니다. 전체 서비스 개인정보처리방침은 정식 상업 운영 전에 별도로 마련합니다.</p></section>"""
    write(out,"privacy/index.html",shell("방문 통계 수집 안내 | 하루놀자","선택적 방문 통계 수집과 설정 변경 안내",base+"/privacy/",privacy,False))
    root.write_text(src,encoding="utf-8")
    ET.register_namespace("",NS)
    tree = ET.Element(f"{{{NS}}}urlset")
    for link in sorted(set(canonical)):
        item = ET.SubElement(tree,f"{{{NS}}}url")
        ET.SubElement(item,f"{{{NS}}}loc").text=link
    ET.ElementTree(tree).write(out/"sitemap.xml",encoding="utf-8",xml_declaration=True)
    write(out,"robots.txt",f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n")
    print("SEO SUMMARY",json.dumps({"detail_pages":len(rows),"indexable_details":indexed,"region_pages":len(region_links),"sitemap_urls":len(set(canonical)),"excluded_invalid_expired_duplicate":skipped},ensure_ascii=False))


if __name__ == "__main__":
    main()
