# -*- coding: utf-8 -*-
"""
backgrounds.py — 카드뉴스 배경 사진을 주제·장별로 미리 받아 둔다.

2026-12-09 지점장님 결정: 배경 사진은 네이버 이미지 검색에서 주제에 맞게 자동으로.
2026-12-14 지점장님 지시: "배경사진이 엉뚱하다. 카드뉴스는 6장이니 마지막 빼고 5장씩,
특히 첫 장은 주제와 맞게."

그래서 주제 하나에 사진 5장을 '장별로' 받는다.
  1번 = 표지(주제와 가장 정확히 맞는 장면), 2~5번 = 내용 카드 1~4, 마지막 장 = 사진 없음.
장별 검색어는 docs/vlog/library.json 의 각 주제 "bg" 배열에 있다
  ({"q": 네이버용 한국어, "en": 무료 사진 대체 검색용 영어}).

엉뚱한 사진이 나오던 원인(2026-12-10 실행 기록):
  - NAVER API HUB 애플리케이션에 이미지 검색이 꺼져 있어(401) 전부 Wikimedia Commons 로 넘어감
  - Commons 는 주제 하나에 영어 검색어 하나뿐이라 외국 병원·군 의료선 사진 등이 섞임
  - 결과가 없는 주제는 '다른 주제' 사진을 빌려 씀(연말정산에 카페 상담 사진 등)
고친 점:
  - 장마다 따로 검색, 후보의 제목·태그가 검색어와 얼마나 맞는지 점수로 골라 씀
  - 표지는 핵심 단어가 반드시 맞아야 하고 점수 기준도 더 높다
  - 다른 주제 사진은 절대 빌려 쓰지 않는다(없으면 같은 주제의 다른 장 사진, 그것도 없으면 색 바탕)
  - 대체 사진은 Openverse(상업 이용 가능 라이선스만), 사람 나온 사진 제외. Commons 는 사용 중지

팀장용 페이지는 정적 페이지라 브라우저에서 네이버 API를 부를 수 없다(비밀 키가 드러나고
CORS 에 막힘). 그래서 사진을 미리 받아 docs/vlog/bg/ 에 같은 출처로 둔다.
같은 출처라야 캔버스에 그린 뒤 PNG 로 저장할 수 있다.

이 저장소는 NAVER API HUB 를 쓴다(topics.py 와 같은 키·같은 방식).
결과: docs/vlog/bg/<주제id>_<장번호>.jpg, docs/vlog/bg/index.json
"""
import io
import json
import os
import re
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests
from PIL import Image

KST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "docs", "vlog", "library.json")
OUT = os.path.join(ROOT, "docs", "vlog", "bg")
HUB = "https://naverapihub.apigw.ntruss.com/search/v1/image"
UA = "richup-cardnews/1.1 (https://github.com/a87330815/issue-reels)"
SLOTS = 5                   # 표지 1 + 내용 카드 4 (마지막 장은 사진 없음)
W, H = 1080, 1350           # 카드 크기
MIN_PX = 700

# 제목에 이런 말이 있으면 뺀다 — 자극적이거나 상품 광고·로고·글자 이미지일 가능성이 큰 것
DROP = re.compile(r"(사망|사고현장|시신|혈흔|로고|logo|배너|banner|광고|이벤트|포스터|"
                  r"카드뉴스|인포그래픽|도표|그래프|캡처|캡쳐|썸네일|일러스트|아이콘|"
                  r"보험사|삼성|한화|교보|DB|현대해상|KB|메리츠|롯데|흥국|동양|라이나|AIA|"
                  r"연예|배우|가수|아이돌|선수|대통령|의원|장관|"
                  # 2026-12-14 실제 수집 결과에서 나온 잡음: 쇼핑 상품, 그림·글씨 이미지, 게임, 정치·행사
                  r"크몽|벡터|vector|freepik|스톡|stock|unsplash|pixabay|pexels|게티|getty|셔터스톡|"
                  r"OGQ|템플릿|엑셀|PPT|양식|서식|만화|웹툰|캐릭터|이모티콘|굿즈|"
                  r"게임|인벤|엽기|격투기|모델링|3D|AI로|"
                  r"세트|무료배송|판매|구매|스토어|쿠팡|11번가|G마켓|옥션|최저가|정품|사이즈|색상|"
                  r"\d+\s*[Pp]\b|\d+\s*ml|제거제|용품|케이스|수납|거치|"
                  r"위원회|국회|기자회견|훈련|시장|군수|구청장|도지사|청장|총재|회장|대표이사|"
                  r"사형|살인|범죄|경찰|검찰|재판|무죄)", re.I)
# 무료 사진(영어 제목)용 — 외국 군·의료선, 수술·사고, 그림·지도 같은 엉뚱한 것. 단어 단위로만 막는다.
DROP_EN = re.compile(r"\b(army|navy|naval|military|soldiers?|war|usns|uss|ship|surgery|surgical|"
                     r"operating|blood|corpse|dead|injur\w*|wreck\w*|crash\w*|burn\w*|protest\w*|"
                     r"maps?|diagram|chart|screenshot|icon|clipart|illustration|drawing|painting|"
                     r"poster|logo|museum|statue|vintage|antique|1[89]\d\d)\b", re.I)
# 2026-12-14 지점장님: "외국인 사진이 말도 안 된다." 외국 무료 사진에서는 사람이 나온 사진을 아예 쓰지 않는다.
# (사람이 나오는 장면은 네이버 이미지 검색이 켜졌을 때 한국 사진으로만 쓴다)
PEOPLE_EN = re.compile(r"\b(man|men|woman|women|people|person|persons|portrait|couple|family|families|"
                       r"girl|boy|child|children|kids?|baby|senior|elderly|doctor|nurse|patient|worker|"
                       r"business ?man|businesswoman|student|team|crowd|speaker|conference|meeting|"
                       r"lady|gentleman|guy|selfie|face|smil\w*|hands?|mr|mrs|ms|dr|prof\w*|"
                       r"president|minister|ceo|staff|employee|volunteer|wedding|bride|groom)\b", re.I)


def dropped(title):
    return bool(DROP.search(title) or DROP_EN.search(title))


STOP = {"a", "an", "the", "of", "on", "in", "and", "with", "for", "to", "at"}


def words(q):
    return [w for w in re.split(r"\s+", q.lower().strip()) if w and w not in STOP]


def score(text, q):
    """검색어 단어가 후보의 제목·태그에 몇 개 들어 있는지. 영어는 앞 5글자로 느슨하게 맞춘다."""
    t = text.lower()
    hit = 0
    for w in words(q):
        stem = w[:5] if re.match(r"[a-z]", w) else w[:2]
        if stem and stem in t:
            hit += 1
    return hit


def ok_size(w, h):
    return not (w and h and (min(w, h) < MIN_PX or w / h > 2.2))


def get(url, **kw):
    """429(요청 과다)는 잠깐 쉬었다 다시 시도한다."""
    for i in range(3):
        r = requests.get(url, timeout=20, **kw)
        if r.status_code != 429:
            return r
        time.sleep(5 * (i + 1))
    return r


# ── 사진 찾기: 세 곳 ──────────────────────────────────────────

def search_naver(q, cid, csec, n=40):
    r = get(HUB, headers={"X-NCP-APIGW-API-KEY-ID": cid, "X-NCP-APIGW-API-KEY": csec},
            params={"query": q, "display": n, "start": 1, "sort": "sim", "filter": "large"})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} {r.text[:200]}")
    out = []
    for it in r.json().get("items", []):
        title = re.sub(r"<.*?>", "", it.get("title", ""))
        if not it.get("link") or dropped(title):
            continue
        try:
            w, h = int(it.get("sizewidth") or 0), int(it.get("sizeheight") or 0)
        except ValueError:
            w = h = 0
        if not ok_size(w, h):
            continue
        out.append({"url": it["link"], "title": title, "page": it["link"], "text": title})
    return out


def search_openverse(q, n=40):
    """Openverse: 상업 이용 가능한 CC 라이선스 사진만(Flickr 등). 키가 필요 없다."""
    r = get("https://api.openverse.org/v1/images/", headers={"User-Agent": UA}, params={
        "q": q, "page_size": n, "license_type": "commercial", "category": "photograph",
        "mature": "false"})
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        title = it.get("title") or ""
        tags = " ".join(t.get("name", "") for t in (it.get("tags") or []))
        if dropped(title) or PEOPLE_EN.search(f"{title} {tags}") or not it.get("url"):
            continue
        if not ok_size(int(it.get("width") or 0), int(it.get("height") or 0)):
            continue
        out.append({"url": it["url"], "title": title,
                    "page": it.get("foreign_landing_url") or it["url"],
                    "license": f'{it.get("license", "")} {it.get("license_version", "")}'.strip(),
                    "creator": it.get("creator") or "", "text": f"{title} {tags}"})
    return out


def search_commons(q, n=40):
    r = get("https://commons.wikimedia.org/w/api.php", headers={"User-Agent": UA}, params={
        "action": "query", "generator": "search", "gsrsearch": q + " filetype:bitmap",
        "gsrnamespace": 6, "gsrlimit": min(n, 50), "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1600, "format": "json"})
    r.raise_for_status()
    out = []
    for page in r.json().get("query", {}).get("pages", {}).values():
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        if info.get("mime") not in ("image/jpeg", "image/png", "image/webp"):
            continue
        if not ok_size(int(info.get("width") or 0), int(info.get("height") or 0)):
            continue
        meta = info.get("extmetadata") or {}
        title = page.get("title", "").replace("File:", "")
        if dropped(title):
            continue
        cats = (meta.get("Categories") or {}).get("value", "")
        desc = re.sub(r"<.*?>", "", (meta.get("ImageDescription") or {}).get("value", ""))
        if PEOPLE_EN.search(f"{title} {cats} {desc[:300]}"):
            continue
        out.append({
            "url": info.get("thumburl") or info.get("url"), "title": title,
            "page": info.get("descriptionurl") or ("https://commons.wikimedia.org/wiki/" +
                    urllib.parse.quote(page.get("title", "").replace(" ", "_"))),
            "license": (meta.get("LicenseShortName") or {}).get("value", ""),
            "text": f"{title} {cats} {desc[:300]}"})
    return [x for x in out if x.get("url")]


def rank(cands, q, cover, loose=False):
    """검색어와 맞는 정도로 거른다. 첫 단어가 핵심 단어다.
    표지: 핵심 단어 필수 + 검색어 단어 절반 이상. 내용 카드: 핵심 단어 필수.
    loose(네이버 내용 카드): 네이버는 이미 한국어로 비슷한 순서라 거르지 않고 점수 순으로만 줄 세운다."""
    ws = words(q)
    if loose and not cover:
        return [c for _, _, c in sorted(((-score(c["text"], q), i, c) for i, c in enumerate(cands)),
                                         key=lambda x: (x[0], x[1]))]
    need = max(1, (len(ws) + 1) // 2) if cover else 1
    out = []
    for i, c in enumerate(cands):
        s = score(c["text"], q)
        core = score(c["text"], ws[0]) if ws else 0
        if core and s >= need:
            out.append((-s, i, c))       # 점수 높은 것 먼저, 같으면 원래 검색 순서
    return [c for _, _, c in sorted(out, key=lambda x: (x[0], x[1]))]


# ── 받기 ────────────────────────────────────────────────────

def cover_crop(im):
    im = im.convert("RGB")
    s = max(W / im.width, H / im.height)
    im = im.resize((max(W, round(im.width * s)), max(H, round(im.height * s))), Image.LANCZOS)
    l, t = (im.width - W) // 2, (im.height - H) // 2
    return im.crop((l, t, l + W, t + H))


def looks_like_photo(im):
    """흰 바탕 상품 사진·문서·글씨 안내 이미지·일러스트를 거른다(2026-12-14 실제 결과로 기준을 잡음).
    흰 픽셀이 30% 넘으면 상품·문서, 색이 몇 가지뿐이면 그림·도표로 본다."""
    sm = im.convert("RGB").resize((64, 80))
    px = list(sm.getdata())
    white = sum(1 for p in px if min(p) > 225) / len(px)
    if white > 0.30:
        return False, f"흰 바탕 {white:.0%}"
    buckets = {}
    for p in px:
        k = (p[0] // 32, p[1] // 32, p[2] // 32)
        buckets[k] = buckets.get(k, 0) + 1
    top = sum(sorted(buckets.values(), reverse=True)[:6]) / len(px)
    if top > 0.85:
        return False, f"단색 위주 {top:.0%}"
    return True, ""


def fetch(c):
    r = get(c["url"], headers={"User-Agent": UA})
    r.raise_for_status()
    if len(r.content) < 15000:
        raise ValueError("too small")
    im = Image.open(io.BytesIO(r.content))
    if min(im.size) < MIN_PX:
        raise ValueError("low res")
    ok, why = looks_like_photo(im)
    if not ok:
        raise ValueError(why)
    return cover_crop(im)


class Finder:
    def __init__(self, cid, csec):
        self.cid, self.csec = cid, csec
        self.naver_ok = bool(cid and csec)
        self.ov_fail = 0          # Openverse 연속 실패 수. 3번이면 이번 실행에서는 그만 부른다

    def candidates(self, slot, cover):
        """네이버(한국어) → Openverse(영어) → Commons(영어) 순으로, 맞는 후보가 나오면 멈춘다."""
        tries = []
        if self.naver_ok:
            tries.append(("네이버", lambda: rank(search_naver(slot["q"], self.cid, self.csec),
                                                slot["q"], cover, loose=True)))
        if self.ov_fail < 3:
            tries.append(("Openverse", lambda: rank(search_openverse(slot["en"]), slot["en"], cover)))
        # Wikimedia Commons 는 2026-12-14 부터 쓰지 않는다: 제목·설명만으로는 사람(외국인)이 나온
        # 사진을 거를 수 없어 '말도 안 되는 사진'이 나왔다. search_commons 는 참고용으로만 남겨 둔다.
        for name, fn in tries:
            try:
                got = fn()
            except Exception as e:
                print(f"    {name} 검색 실패: {e}")
                if name == "네이버" and "401" in str(e):
                    self.naver_ok = False     # 꺼져 있으면 이번 실행에서는 다시 부르지 않는다
                if name == "Openverse":
                    self.ov_fail += 1
                continue
            if name == "Openverse":
                self.ov_fail = 0
            if got:
                return name, got
            time.sleep(1)
        return None, []


CAND = os.path.join(ROOT, "docs", "vlog", "bg_cand")
PINNED = os.path.join(OUT, "pinned.json")


def dump_candidates(jobs, finder, per=10):
    """사람이 고를 수 있게 장마다 후보를 작은 사진으로 받아 둔다(docs/vlog/bg_cand/).
    고른 것은 docs/vlog/bg/pinned.json 에 {"items": {주제id: {"1": {url,title,page}}}} 로 적는다."""
    import shutil
    shutil.rmtree(CAND, ignore_errors=True)
    os.makedirs(CAND)
    meta = {}
    for tid, slots in jobs:
        for n, slot in enumerate(slots, 1):
            src, cands = finder.candidates(slot, False)   # 사람이 고르니 넓게
            k = 0
            for c in cands[:30]:
                if k >= per:
                    break
                try:
                    im = fetch(c)
                except Exception:
                    continue
                k += 1
                name = f"{tid}_{n}_{k}.jpg"
                im.resize((240, 300)).save(os.path.join(CAND, name), "JPEG", quality=70)
                meta[name] = {"url": c["url"], "title": c["title"], "page": c["page"], "source": src}
            print(f"[{tid}] {n}번 '{slot['q']}' 후보 {k}장")
            time.sleep(1)
    json.dump(meta, open(os.path.join(CAND, "cand.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return 0


def topic_slots(t):
    bg = list(t.get("bg") or [])
    q = t.get("bgq") or t.get("name") or ""
    while len(bg) < SLOTS:                     # bg 가 모자란 주제는 bgq 로 채운다
        bg.append({"q": q, "en": (bg[0]["en"] if bg else q)})
    return bg[:SLOTS]


def main():
    # 이미지 검색을 켠 애플리케이션이 뉴스용과 다르면 NAVER_IMAGE_CLIENT_ID/SECRET 에 따로 넣는다.
    cid = (os.environ.get("NAVER_IMAGE_CLIENT_ID") or os.environ.get("NAVER_CLIENT_ID") or "").strip()
    csec = (os.environ.get("NAVER_IMAGE_CLIENT_SECRET") or os.environ.get("NAVER_CLIENT_SECRET") or "").strip()
    print(f"네이버 애플리케이션 ID 끝자리: ...{cid[-3:] if cid else '없음'}")
    if not cid or not csec:
        print("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 이 없어 무료 사진으로만 찾습니다.")
    lib = json.load(open(LIB, encoding="utf-8"))
    jobs = [(t["id"], topic_slots(t)) for t in lib["topics"]]
    # 준비된 주제에 안 맞는 뉴스(fallback)는 사진 없이 색 바탕으로 둔다.
    # 어떤 뉴스든 같은 사진이 깔려 "계속 비슷한 사진만 나온다"는 지적을 받았다(2026-12-14).
    os.makedirs(OUT, exist_ok=True)
    finder = Finder(cid, csec)
    if os.environ.get("CAND", "").lower() in ("1", "true"):
        return dump_candidates(jobs, finder)
    pinned = {}
    if os.path.exists(PINNED):
        pinned = json.load(open(PINNED, encoding="utf-8")).get("items", {})
    index, keep = {}, {"index.json", "pinned.json"}
    for tid, slots in jobs:
        got, used = [], set()
        for n, slot in enumerate(slots, 1):
            cover = n == 1
            pin = (pinned.get(tid) or {}).get(str(n))
            if pin:
                # 사람이 직접 보고 고른 사진. 검색하지 않고 그 사진을 쓴다.
                src, cands = "고정", [dict(pin, page=pin.get("page") or pin["url"])]
            else:
                src, cands = finder.candidates(slot, cover)
            saved = None
            for c in cands[:12]:
                if c["url"] in used:
                    continue
                name = f"{tid}_{n}.jpg"
                try:
                    fetch(c).save(os.path.join(OUT, name), "JPEG", quality=80, optimize=True,
                                  progressive=True)
                except Exception as e:
                    print(f"    건너뜀 {c['url'][:60]}: {e}")
                    continue
                used.add(c["url"])
                saved = {"slot": n, "file": f"bg/{name}", "q": slot["q"], "source": src,
                         "title": c["title"], "page": c["page"]}
                for k in ("license", "creator"):
                    if c.get(k):
                        saved[k] = c[k]
                break
            mark = "표지" if cover else f"{n - 1}번 카드"
            print(f"[{tid}] {mark} '{slot['q']}' / '{slot['en']}' → "
                  + (f"{src}: {saved['title'][:60]}" if saved else "맞는 사진 없음"))
            if not saved and pin and os.path.exists(os.path.join(OUT, f"{tid}_{n}.jpg")):
                # 고정 사진 주소가 잠깐 안 열리면 지난번 받아 둔 파일을 그대로 둔다
                saved = {"slot": n, "file": f"bg/{tid}_{n}.jpg", "q": slot["q"], "source": "고정",
                         "title": pin.get("title", ""), "page": pin.get("page") or pin["url"]}
            if saved:
                got.append(saved)
                keep.add(f"{tid}_{n}.jpg")
            time.sleep(3)             # Openverse 무료 한도(분당 요청 수)를 넘지 않게
        if got:
            index[tid] = got
        else:
            print(f"[{tid}] 맞는 사진이 한 장도 없어 색 바탕으로 둡니다(다른 주제 사진은 쓰지 않음).")
    if not index:
        # 2026-12-14: 그래도 옛 사진(외국인 사진)을 남겨 두면 안 된다. 비우고 색 바탕으로 둔다.
        print("::warning::한 장도 받지 못했습니다. 옛 사진을 지우고 모든 주제를 색 바탕으로 둡니다. "
              "네이버 API HUB 애플리케이션에서 이미지 검색을 켜면 다음 실행부터 사진이 들어갑니다.")
    # 이번에 쓰지 않은 옛 파일은 지운다(엉뚱한 옛 사진이 남지 않게)
    for f in os.listdir(OUT):
        if f not in keep:
            os.remove(os.path.join(OUT, f))
    json.dump({"updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
               "note": "주제별 자동 배경 사진입니다. slot 1=표지, 2~5=내용 카드, 마지막 장은 사진 없음. "
                       "사진별 원문 링크와 이용조건을 게시 전에 확인하세요.",
               "items": index},
              open(os.path.join(OUT, "index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
