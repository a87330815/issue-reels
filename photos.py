# -*- coding: utf-8 -*-
"""
photos.py — 카드뉴스 배경 사진 수집기

무료·무인증 소스를 우선으로 상업적 이용 가능한 사진을 받아온다.
우선순위:
  1) Unsplash      — UNSPLASH_ACCESS_KEY 가 있을 때만 (품질·적합도 최상)
  2) Openverse     — 키 불필요. CC0/PDM(퍼블릭도메인)만 필터 → 출처표기 의무 없음
  3) Wikimedia     — 키 불필요. 최후 폴백

GitHub Actions 러너에서 실행하는 것을 전제로 한다.
(로컬 컨테이너는 프록시가 외부 이미지 사이트를 차단함)
"""
import io
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse

import requests
from PIL import Image

UA = "issue-reels-cardnews/1.0 (https://github.com/a87330815/issue-reels)"
TIMEOUT = 20
CARD_W, CARD_H = 1080, 1350

# ── 네이버 이미지 검색 — NAVER API HUB (최우선 소스) ──────────
# https://naverapihub.apigw.ntruss.com  (2026-07 이후 신규 발급처)
NAVER_SEARCH_CLIENT_ID = os.environ.get("NAVER_SEARCH_CLIENT_ID", "").strip()
NAVER_SEARCH_CLIENT_SECRET = os.environ.get("NAVER_SEARCH_CLIENT_SECRET", "").strip()

# ── 한국어 → 영문 검색어 매핑 ─────────────────
# 소제목/제목에 아래 키가 포함되면 해당 영문 쿼리를 사용한다. 긴 키부터 매칭.
KEYWORD_MAP = {
    "마이클 잭슨": "Michael Jackson official portrait concert performance Neverland estate",
    "마이클잭슨": "Michael Jackson official portrait concert performance Neverland estate",
    # 한국 경제 / 기준금리 — 승인된 7장 기준본의 장면 역할에 맞춘다.
    "기준금리": "Bank of Korea Seoul monetary policy interest rate",
    "금리 동결": "Bank of Korea monetary policy meeting Seoul",
    "동결 이유": "Bank of Korea governor press conference monetary policy",
    "동결": "Bank of Korea monetary policy meeting Seoul",
    "한국은행": "Bank of Korea Seoul building governor press conference",
    "환율 영향": "South Korean won US dollar exchange rate Seoul trading screen",
    "환율": "South Korean won US dollar exchange rate Seoul",
    "원달러": "South Korean won US dollar exchange rate",
    "대출금리": "South Korea bank loan interest rate consultation",
    "주택담보대출": "South Korea bank mortgage loan consultation",
    "예금금리": "South Korea bank savings deposit interest rate smartphone",
    "예금": "South Korea bank savings deposit interest rate",
    "핵심 정리": "Seoul financial district skyline economy",
    "시장 영향": "Seoul financial market trading screen economy",
    # 교통
    "KTX": "ktx high speed train station",
    "SRT": "high speed train platform",
    "코레일": "korea train station platform",
    "열차": "train railway station",
    "기차": "train railway",
    "고속버스": "intercity bus terminal",
    "좌석": "train seats interior",
    "예매": "booking ticket smartphone",
    "승차권": "train ticket",
    "앱": "smartphone app mobile",
    "명절": "travel luggage station crowd",
    # 생활 / 암표
    "암표": "concert crowd stage",
    "콘서트": "concert crowd lights",
    "공연": "concert stage performance",
    "티켓": "event ticket",
    "스포츠": "stadium sports crowd",
    "야구": "baseball stadium",
    "신고": "smartphone report call",
    "포상금": "cash reward money",
    "과징금": "money fine penalty",
    "플랫폼": "laptop online marketplace",
    # 돈 / 물가
    "노란우산": "small business owner shop",
    "공제": "tax documents calculator",
    "소득공제": "tax form calculator",
    "종합소득세": "tax paperwork desk",
    "자영업": "small business owner store",
    "소상공인": "small shop owner counter",
    "퇴직금": "retirement savings money",
    "적립": "savings coins jar",
    "납입": "money savings bank",
    "은행": "bank building finance",
    "절세": "calculator money tax",
    "가입": "signing contract document",
    "이자": "finance chart money",
    # 주거
    "전세": "apartment building keys",
    "월세": "apartment rent keys",
    "청약": "apartment building city",
    "주택": "house residential",
    "아파트": "apartment building",
    "대출": "loan contract signing",
    # 안전
    "화재": "fire safety extinguisher",
    "안전": "safety helmet warning",
    "재난": "emergency alert phone",
    "보험": "insurance documents desk",
}

# 카테고리 기본 쿼리 (키워드 매칭 실패 시)
CATEGORY_MAP = {
    "교통": "train station platform korea",
    "생활": "city street people daily life",
    "돈·물가": "money finance calculator desk",
    "돈": "money finance calculator",
    "주거": "apartment building residential",
    "안전": "safety emergency warning",
    "재테크": "money savings investment planning desk",
    "저축·투자": "stock chart investment portfolio finance",
    "보험·연금": "retirement pension insurance document",
    "세금·절약": "tax calculator receipt savings piggybank",
    "돈습관": "wallet money budgeting paycheck",
    "경제상식": "South Korea financial news Seoul economy",
    "인물화제": "Korean public figure portrait career interview",
}
DEFAULT_QUERY = "city office desk modern"

# 금융 콘텐츠라고 매번 차트·휴대폰만 보여주면 피드가 복사본처럼 보인다.
# 같은 경제 주제라도 사람/사물/장소/행동을 번갈아 검색해 첫 장면의 인상을 바꾼다.
VISUAL_ANGLES = (
    "dramatic human reaction close up",
    "hands making difficult money decision",
    "Korean office worker worried portrait",
    "Seoul street consumer daily life",
    "wallet receipt calculator close up",
    "bank consultation Korean customer",
    "business meeting tense moment",
    "shopping cart price comparison",
)

PHOTO_HISTORY = os.path.join("out", "photo_history.json")


def load_photo_history(path=PHOTO_HISTORY):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def save_photo_history(rows, path=PHOTO_HISTORY, limit=160):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows[-limit:], f, ensure_ascii=False, indent=2)


def varied_query(query, stem, slot, category):
    """경제 커버가 차트 사진으로 고정되지 않도록 시각적 앵글을 섞는다."""
    if slot != "cover" or category not in {
            "재테크", "저축·투자", "보험·연금", "세금·절약", "돈습관", "경제상식"}:
        return query
    seed = int(hashlib.sha256(f"{stem}:{query}".encode("utf-8")).hexdigest()[:8], 16)
    angle = VISUAL_ANGLES[seed % len(VISUAL_ANGLES)]
    # 고유 인물·기관 검색은 훼손하지 않고, 범용 금융 이미지에만 앵글을 더한다.
    if any(x in query.lower() for x in ("chart", "finance", "market", "economy", "money", "investment")):
        return f"{angle} {query}"
    return query

# 카테고리별로 절대 섞이면 안 되는 소재. 무료 이미지 검색이 넓은 쿼리를
# 외국 화폐·가상자산·부동산 생활정보로 해석하는 문제를 차단한다.
CATEGORY_BLOCK = {
    "경제": re.compile(
        r"(bitcoin|crypto|cryptocurrency|ethereum|blockchain|nft|"
        r"india|indian|rupee|pakistan|peso|ruble|yuan|renminbi|"
        r"apartment|real[ _-]?estate|property|house|housing)", re.I),
}

ECONOMY_REQUIRED = re.compile(
    r"(korea|korean|seoul|bank|interest|rate|finance|financial|economy|"
    r"exchange|currency|won|dollar|loan|deposit|saving|market|trading)", re.I)


def build_query(text, category=""):
    """소제목/제목에서 영문 검색어를 뽑는다."""
    t = text or ""
    if "마이클 잭슨" in t or "마이클잭슨" in t:
        if "딸" in t or "daughter" in t:
            return "Michael Jackson daughter Paris Jackson portrait family estate"
        return "Michael Jackson official portrait concert performance Neverland estate"
    # 긴 키워드 우선 매칭 (부분 문자열 충돌 방지)
    for k in sorted(KEYWORD_MAP, key=len, reverse=True):
        if k in t:
            return KEYWORD_MAP[k]
    return CATEGORY_MAP.get(category, DEFAULT_QUERY)


# ── 공급자별 검색 ────────────────────────────
def search_naver(query_kr, n=10):
    """네이버 이미지 검색 — 한국어 그대로 검색, 인물·장소·상품 정확도 높음."""
    if not NAVER_SEARCH_CLIENT_ID or not NAVER_SEARCH_CLIENT_SECRET:
        return []
    url = "https://naverapihub.apigw.ntruss.com/search/v1/image"
    headers = {
        "X-NCP-APIGW-API-KEY-ID": NAVER_SEARCH_CLIENT_ID,
        "X-NCP-APIGW-API-KEY": NAVER_SEARCH_CLIENT_SECRET,
        "User-Agent": UA,
    }
    params = {"query": query_kr, "display": max(n, 30), "sort": "sim", "filter": "large"}
    r = requests.get(url, headers=headers, params=params, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for it in r.json().get("items", []):
        link = it.get("link", "")
        if not link:
            continue
        out.append({
            "url": link,
            "title": re.sub(r"<.*?>", "", it.get("title", "")),
            "source": "Naver",
            "creator": it.get("sizeheight", ""),
            "license": "editorial",
            "page": it.get("sourceUrl") or link,
        })
    return out


def search_unsplash(query, key, n=8):
    """Unsplash — 상업적 이용 자유, 출처표기 의무 없음."""
    url = "https://api.unsplash.com/search/photos"
    params = {"query": query, "per_page": n, "orientation": "portrait",
              "content_filter": "high"}
    r = requests.get(url, params=params, timeout=TIMEOUT,
                     headers={"Authorization": f"Client-ID {key}", "User-Agent": UA})
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        u = (it.get("urls") or {}).get("regular")
        if not u:
            continue
        out.append({
            "url": u,
            "title": (it.get("description") or it.get("alt_description") or ""),
            "source": "Unsplash",
            "creator": ((it.get("user") or {}).get("name") or ""),
            "license": "Unsplash License",
            "page": ((it.get("links") or {}).get("html") or ""),
        })
    return out


def search_openverse(query, n=12):
    """Openverse — 키 불필요.
    cc0/pdm(표기 불필요) + by(표기만 하면 상업적 이용 자유)까지 받아 후보 풀을 넓힌다.
    share-alike·비상업·변경금지는 제외. 비율 제한은 두지 않는다 (cover 크롭으로 흡수)."""
    url = "https://api.openverse.org/v1/images/"
    hdr = {"User-Agent": UA, "Accept": "application/json"}
    r = requests.get(url, timeout=TIMEOUT, headers=hdr,
                     params={"q": query, "license": "cc0,pdm,by",
                             "page_size": n, "mature": "false"})
    if r.status_code == 400:
        # license 조합을 거부하는 경우 표기 불필요 라이선스로만 재시도
        r = requests.get(url, timeout=TIMEOUT, headers=hdr,
                         params={"q": query, "license": "cc0,pdm",
                                 "page_size": n, "mature": "false"})
    r.raise_for_status()
    out = []
    for it in r.json().get("results", []):
        u = it.get("url")
        if not u:
            continue
        out.append({
            "url": u,
            "title": it.get("title") or "",
            "source": it.get("source") or "Openverse",
            "creator": it.get("creator") or "",
            "license": (it.get("license") or "").upper(),
            "page": it.get("foreign_landing_url") or "",
        })
    return out


# 상업적 이용이 가능하고 share-alike 전염성이 없는 라이선스만 허용
_OK_LICENSE = re.compile(
    r"^(public[ -]domain|pd|pdm|cc0|cc[ -]pd|no[ -]restrictions|"
    r"cc[ -]by([ -]\d|$)|attribution([ -]\d|$))", re.I)

def _license_ok(name):
    n = (name or "").strip()
    if not n:
        return False
    # share-alike(전염성), 비상업, 변경금지는 제외
    if re.search(r"([ -]sa\b|share.?alike|[ -]nc\b|noncommercial|non-commercial|"
                 r"[ -]nd\b|noderiv)", n, re.I):
        return False
    return bool(_OK_LICENSE.match(n))


def search_wikimedia(query, n=12):
    """Wikimedia Commons — 키 불필요. 최후 폴백.
    share-alike/비상업/변경금지 라이선스는 제외한다."""
    url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query", "generator": "search", "gsrsearch": f"{query} filetype:bitmap",
        "gsrnamespace": "6", "gsrlimit": str(n), "prop": "imageinfo",
        "iiprop": "url|extmetadata", "iiurlwidth": "1400", "format": "json",
    }
    r = requests.get(url, params=params, timeout=TIMEOUT, headers={"User-Agent": UA})
    r.raise_for_status()
    pages = ((r.json().get("query") or {}).get("pages") or {})
    out = []
    for p in pages.values():
        ii = (p.get("imageinfo") or [{}])[0]
        u = ii.get("thumburl") or ii.get("url")
        if not u:
            continue
        meta = ii.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName") or {}).get("value", "")
        if not _license_ok(lic):
            continue
        out.append({
            "url": u,
            "title": p.get("title") or "",
            "source": "Wikimedia Commons",
            "creator": re.sub(r"<[^>]+>", "", (meta.get("Artist") or {}).get("value", ""))[:60],
            "license": lic,
            "page": ii.get("descriptionurl") or "",
        })
    return out


# 한국 소비자 대상 카드뉴스에 실리면 곤란한 소재를 제목·출처 URL에서 걸러낸다.
# (예: "korean won" 검색에 북한 원화 지폐가 걸려 김일성 초상이 배경으로 깔린 사례)
_BLOCK_RE = re.compile(
    r"(north[ _-]?korea|dprk|democratic[ _-]people|pyongyang|kim[ _-]il[ _-]sung|"
    r"kim[ _-]jong|juche|nazi|swastika|hitler|isis|taliban|"
    r"corpse|autopsy|funeral|grave|cemetery|protest|riot|war|weapon|gun|rifle)",
    re.I)

def _content_ok(cand, category=""):
    hay = " ".join(str(cand.get(k, "")) for k in ("title", "page", "url", "creator"))
    if _BLOCK_RE.search(hay):
        return False
    blocked = CATEGORY_BLOCK.get(category)
    if blocked and blocked.search(hay):
        return False
    if category == "경제" and not ECONOMY_REQUIRED.search(hay):
        return False
    return True


# 검색어를 줄여가며 재시도하다 보면 "Korean" 한 단어까지 내려가고,
# 그러면 무료 풀은 "Korean War 군번줄" 같은 걸 내준다. 주제와 겹치는
# 말이 거의 없는 후보는 배경으로 깔리면 안 되므로 점수로 걸러낸다.
_STOP = {"a", "an", "the", "of", "in", "on", "at", "with", "and", "or",
         "for", "to", "by", "from", "about"}


def _terms(query):
    return [w for w in re.findall(r"[a-z]+", query.lower())
            if w not in _STOP and len(w) > 2]


def relevance(cand, terms):
    """후보 설명에 원래 검색어의 낱말이 몇 개나 나오는지."""
    hay = " ".join(str(cand.get(k, "")) for k in ("title", "page", "url")).lower()
    hit = set()
    for t in terms:
        # 복수형까지 느슨하게 본다 (grandchild / grandchildren)
        if t in hay or t.rstrip("s") in hay:
            hit.add(t)
    return len(hit)


def search_all(query, n=12, category="", query_kr=""):
    """공급자를 순서대로 시도해 후보 목록을 만든다.
    앞 공급자 결과가 적으면 뒤 공급자 결과를 이어 붙여 중복 회피 여지를 남긴다.
    네이버(한국어)를 최우선으로, Unsplash/Openverse(영문)를 폴백으로 사용한다."""
    key = os.environ.get("UNSPLASH_ACCESS_KEY", "").strip()
    providers = []
    # 인물 화제는 수익화·저작권 안전을 위해 네이버 기사사진(editorial)을 쓰지 않는다.
    # Commons/Openverse의 허용 라이선스와 Unsplash만 사용한다.
    if category == "인물화제":
        providers.append(("wikimedia", lambda: search_wikimedia(query, n), False))
        providers.append(("openverse", lambda: search_openverse(query, n), False))
        if key:
            providers.append(("unsplash", lambda: search_unsplash(query, key, n), True))
    else:
        # 네이버: 한국어 원문으로 검색 → 인물/장소/상품 정확도 높음
        if query_kr and NAVER_SEARCH_CLIENT_ID:
            providers.append(("naver", lambda: search_naver(query_kr, n), True))
        if key:
            providers.append(("unsplash", lambda: search_unsplash(query, key, n), True))
        providers.append(("openverse", lambda: search_openverse(query, n), False))
        providers.append(("wikimedia", lambda: search_wikimedia(query, n), False))

    merged = []
    for name, fn, trusted in providers:
        try:
            res = fn()
            kept = [c for c in res if _content_ok(c, category)]
            dropped = len(res) - len(kept)
            print(f"    [{name}] {len(kept)}건 후보" + (f" (부적합 {dropped}건 제외)" if dropped else ""))
            for c in kept:
                c["_trusted"] = trusted
            merged.extend(kept)
        except Exception as e:
            print(f"    [{name}] 실패: {e}")
        # 충분히 모였고 선두 공급자면 더 찾지 않는다
        # 네이버 상위 결과만 반복 사용하지 않도록 다른 공급자도 끝까지 합친다.
        # 충분한 후보가 쌓여도 Unsplash까지 확인한 뒤에만 중단한다.
        if len(merged) >= n * 3 and name == "unsplash":
            break
    return merged


def search_with_fallback(query, n=12, min_needed=3, category="", query_kr=""):
    """무료 CC 풀은 어휘가 얕아 4단어짜리 구체적 검색어가 0건을 내기 쉽다.
    결과가 모자라면 뒤 단어부터 떼어내며 점점 넓은 검색어로 재시도한다.
    query_kr이 있으면 네이버에 한국어 원문으로 검색한다."""
    words = query.split()
    terms = _terms(query)
    # 낱말 하나까지 줄이면 주제를 잃는다. 최소 두 낱말은 남긴다.
    floor = 2 if len(words) > 2 else 1
    tried = set()
    out = []
    for k in range(len(words), floor - 1, -1):
        q = " ".join(words[:k])
        if q in tried:
            continue
        tried.add(q)
        if k < len(words):
            print(f"    ↻ 재시도: \"{q}\"")
        seen = {x["url"] for x in out}
        out.extend(c for c in search_all(q, n, category, query_kr=query_kr) if c["url"] not in seen)
        if len(out) >= min_needed:
            break

    # 공급자와 무관하게 검색어 적합도를 확인한다. Unsplash도 넓은 경제
    # 쿼리에서 가상화폐·외국 화폐를 돌려줄 수 있어 무조건 신뢰하지 않는다.
    trusted = [c for c in out if c.get("_trusted")]
    untrusted = [c for c in out if not c.get("_trusted")]

    need = 2 if len(terms) >= 3 else 1
    if untrusted:
        scored = sorted(((relevance(c, terms), c) for c in untrusted),
                        key=lambda p: -p[0])
        filtered = [c for s, c in scored if s >= need]
        if len(filtered) < len(untrusted):
            print(f"    적합도 통과 {len(filtered)}/{len(untrusted)}건 (Openverse/Wikimedia)")
    else:
        filtered = []

    trusted_scored = sorted(((relevance(c, terms), c) for c in trusted),
                            key=lambda p: -p[0])
    trusted_filtered = [c for s, c in trusted_scored if s >= 1]
    kept = trusted_filtered + filtered
    if trusted:
        print(f"    Unsplash 적합도 통과 {len(trusted_filtered)}/{len(trusted)}건")
    if not kept:
        print(f"    ✗ 적합한 후보 없음 — 사진 없이 진행")
    return kept


# ── 다운로드 & 크롭 ──────────────────────────
def cover_crop(im, w=CARD_W, h=CARD_H):
    """비율 유지하며 중앙 기준 'cover' 크롭."""
    im = im.convert("RGB")
    src_ratio = im.width / im.height
    dst_ratio = w / h
    if src_ratio > dst_ratio:
        new_h = h
        new_w = max(w, int(round(h * src_ratio)))
    else:
        new_w = w
        new_h = max(h, int(round(w / src_ratio)))
    im = im.resize((new_w, new_h), Image.LANCZOS)
    left = (new_w - w) // 2
    top = (new_h - h) // 2
    return im.crop((left, top, left + w, top + h))


# 카드 크기로 미리 잘라 저장하면 원본 해상도를 버리게 된다. 매거진 레이아웃은
# 얼굴 위치를 찾아 당겨 자르므로 원본 화소가 남아 있어야 한다. 저장은 원본
# 비율 그대로 두고, 긴 변만 제한해 용량을 잡는다. 크롭은 cardnews.py가 한다.
KEEP_MAX = 2000

def keep_original(im, max_edge=KEEP_MAX):
    """비율을 유지한 채 긴 변만 제한한다. 확대는 하지 않는다."""
    im = im.convert("RGB")
    long_edge = max(im.size)
    if long_edge > max_edge:
        s = max_edge / long_edge
        im = im.resize((max(1, int(round(im.width * s))),
                        max(1, int(round(im.height * s)))), Image.LANCZOS)
    return im


def download_photo(candidates, out_path, min_px=500, used=None):
    """후보를 순서대로 받아 첫 성공분을 저장. 성공 시 메타 dict 반환.
    used에 이미 쓴 URL을 담아두면 슬라이드 간 사진 중복을 피한다."""
    used = used if used is not None else set()
    for c in candidates:
        if c["url"] in used:
            continue
        try:
            r = requests.get(c["url"], timeout=TIMEOUT,
                             headers={"User-Agent": UA}, stream=True)
            r.raise_for_status()
            data = r.content
            if len(data) < 5000:
                continue
            im = Image.open(io.BytesIO(data))
            if min(im.size) < min_px:
                continue
            keep_original(im).save(out_path, "JPEG", quality=90)
            used.add(c["url"])
            meta = dict(c)
            meta["file"] = out_path
            return meta
        except Exception as e:
            print(f"    다운로드 실패 ({c.get('url','')[:60]}): {e}")
            continue
    return None


def download_custom_url(url, out_path):
    """커스텀 URL에서 직접 다운로드. 성공 시 True."""
    try:
        r = requests.get(url, timeout=TIMEOUT,
                         headers={"User-Agent": UA}, stream=True)
        r.raise_for_status()
        data = r.content
        if len(data) < 5000:
            print(f"    ✗ 너무 작은 파일 ({len(data)}B)")
            return False
        im = Image.open(io.BytesIO(data))
        keep_original(im).save(out_path, "JPEG", quality=90)
        return True
    except Exception as e:
        print(f"    ✗ 커스텀 URL 다운로드 실패: {e}")
        return False


def load_custom_urls(script_path):
    """out/photos/custom_urls.json에서 이 대본의 커스텀 URL 매핑을 찾는다."""
    stem = os.path.splitext(os.path.basename(script_path))[0]
    # custom_urls.json은 대본 디렉터리의 부모 또는 out/photos/에 위치
    for candidate in [
        os.path.join(os.path.dirname(os.path.dirname(script_path)), "photos", "custom_urls.json"),
        os.path.join("out", "photos", "custom_urls.json"),
    ]:
        if os.path.isfile(candidate):
            with open(candidate, encoding="utf-8") as f:
                data = json.load(f)
            return data.get(stem, {})
    return {}


def fetch_for_script(script_path, out_dir):
    """대본 JSON을 읽어 커버 + 각 씬의 배경 사진을 받는다."""
    with open(script_path, encoding="utf-8") as f:
        sc = json.load(f)

    os.makedirs(out_dir, exist_ok=True)
    category = (sc.get("meta") or {}).get("category", "")
    manifest = {"photos": {}, "credits": []}
    stem = os.path.splitext(os.path.basename(script_path))[0]
    photo_history = load_photo_history()
    recent_rows = photo_history[-160:]
    recent_urls = {r.get("url") for r in recent_rows if r.get("url")}
    recent_pages = {r.get("page") for r in recent_rows if r.get("page")}

    # 커스텀 URL 매핑 로드 (뉴스 기사 실제 사진)
    custom_urls = load_custom_urls(script_path)
    if custom_urls:
        print(f"  📸 커스텀 URL {len(custom_urls)}건 발견 — 우선 다운로드")

    # 커버: 제목 기준. image가 있으면 검색하지 않고 검증된 지정 사진을 쓴다.
    cover = sc.get("cover") or {}
    targets = [("cover", sc.get("title", ""), cover.get("photo_query"), cover.get("image"))]
    for i, scene in enumerate(sc.get("scenes", [])):
        targets.append((f"scene{i+1}", scene.get("subtitle", ""),
                        scene.get("photo_query"), scene.get("image")))

    # 사용자가 최종 승인한 기준금리 7장 ZIP은 이 주제의 골든 샘플이다.
    # 같은 기준금리 대본을 다시 시험할 때 무료 검색 사진으로 품질을 낮추지
    # 않고, 승인본 1~6장의 사진 영역을 그대로 사용한다. 7장은 cardnews.py의
    # 고정 아웃트로가 담당한다.
    ref_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets",
                           "cardnews_reference", "jjombwabwa-cardnews-7-v1")
    ref_names = ["01_표지.png", "02_동결이유.png", "03_환율영향.png",
                 "04_대출금리.png", "05_예금금리.png", "06_핵심정리.png"]
    if "기준금리 3.00%" in (sc.get("title") or "") and all(
            os.path.isfile(os.path.join(ref_dir, n)) for n in ref_names):
        print("  승인 기준본 사진 6장 사용 — 무료 검색으로 대체하지 않습니다")
        for (slot, _, _, _), name in zip(targets, ref_names):
            src = os.path.join(ref_dir, name)
            dst = os.path.join(out_dir, f"approved_{slot}.jpg")
            im = Image.open(src).convert("RGB")
            im.crop((0, 0, im.width, min(700, im.height))).save(dst, "JPEG", quality=96)
            manifest["photos"][slot] = os.path.basename(dst)
            manifest["credits"].append({
                "slot": slot, "query": "approved_reference",
                "source": "jjombwabwa-cardnews-7-v1", "creator": "쫌봐봐",
                "license": "owned", "page": name,
            })
        manifest["wanted"] = len(targets)
        manifest["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        mpath = os.path.join(out_dir, "photos.json")
        with open(mpath, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
        print(f"  → 승인 기준본 {len(manifest['photos'])}/{len(targets)}장 저장")
        return manifest

    used = set(recent_urls)  # 최근 게시물과 같은 대본 안의 사진 중복 방지
    for slot, text, explicit, direct_image in targets:
        # 특정 인물·상품·장소는 대본에 검증된 image URL을 지정한다.
        # 지정 사진이 있는데 일반 검색 결과로 덮어쓰면 다른 인물이 나올 수 있다.
        if direct_image:
            path = os.path.join(out_dir, f"{slot}.jpg")
            print(f"  [{slot}] 지정 이미지 → {direct_image[:60]}...")
            if download_custom_url(direct_image, path):
                manifest["photos"][slot] = os.path.basename(path)
                manifest["credits"].append({
                    "slot": slot, "query": "direct_image", "source": "script_image",
                    "creator": "공식 제공처", "license": "editorial", "page": direct_image,
                })
                print(f"    ✓ {slot} ← 지정 이미지")
                continue
            print(f"    ✗ 지정 이미지 실패, 폴백 검색으로 전환")

        # 커스텀 URL이 있으면 우선 사용
        if slot in custom_urls:
            path = os.path.join(out_dir, f"{slot}.jpg")
            print(f"  [{slot}] 커스텀 URL → {custom_urls[slot][:60]}...")
            if download_custom_url(custom_urls[slot], path):
                manifest["photos"][slot] = os.path.basename(path)
                manifest["credits"].append({
                    "slot": slot, "query": "custom_url", "source": "news_article",
                    "creator": "뉴스기사", "license": "editorial", "page": custom_urls[slot],
                })
                print(f"    ✓ {slot} ← 뉴스기사 사진")
                continue
            print(f"    ✗ 커스텀 URL 실패, 폴백 검색으로 전환")
        q = explicit or build_query(text, category)
        q = varied_query(q, stem, slot, category)
        # 네이버에는 한국어 원문(소제목)을 그대로 보내 인물/장소/상품 정확도를 높인다
        title_kr = (sc.get("title") or "").strip()
        kr = " ".join(x for x in (title_kr, text.strip() if text else "") if x)
        print(f"  [{slot}] '{text}' → \"{q}\"" + (f"  (네이버: \"{kr}\")" if kr else ""))
        cands = search_with_fallback(q, category=category, query_kr=kr)
        fresh = [x for x in cands
                 if x.get("url") not in recent_urls
                 and x.get("page") not in recent_pages]
        if fresh:
            cands = fresh
        elif cands:
            # 최근 사용 사진뿐이면 같은 이미지를 재사용하지 않고 다른 검색어·공급자로 넘긴다.
            print("    ⚠ 최근 사용 사진만 검색됨 — 재사용하지 않고 대체 검색")
            cands = []
        if not cands:
            # 너무 구체적인 뉴스 검색어가 0건이면 허용 카테고리의 넓은
            # 사진 풀에서 다시 찾는다. 사진 없는 카드 생성은 금지하되,
            # 부동산·생활정보 같은 다른 주제로 빠지지는 않게 한다.
            fallback_q = CATEGORY_MAP.get(category, DEFAULT_QUERY)
            if fallback_q != q:
                print(f"    ↻ 카테고리 대체 검색: \"{fallback_q}\"")
                cands = [x for x in search_with_fallback(fallback_q, category=category)
                         if x.get("url") not in recent_urls
                         and x.get("page") not in recent_pages]
        if not cands:
            print(f"    ✗ {slot}: 대체 검색까지 후보 없음")
            continue
        path = os.path.join(out_dir, f"{slot}.jpg")
        meta = download_photo(cands, path, used=used)
        if meta:
            manifest["photos"][slot] = os.path.basename(path)
            manifest["credits"].append({
                "slot": slot, "query": q, "source": meta["source"],
                "creator": meta["creator"], "license": meta["license"], "page": meta["page"],
            })
            print(f"    ✓ {slot} ← {meta['source']} ({meta['license']})")
            recent_urls.add(meta.get("url"))
            if meta.get("page"):
                recent_pages.add(meta.get("page"))
            photo_history.append({
                "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "stem": stem, "slot": slot, "query": q,
                "url": meta.get("url", ""), "page": meta.get("page", ""),
            })
        else:
            print(f"    ✗ {slot}: 다운로드 전부 실패")
        time.sleep(0.4)  # 공용 API 예의

    manifest["wanted"] = len(targets)
    manifest["fetched_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    mpath = os.path.join(out_dir, "photos.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    save_photo_history(photo_history)
    print(f"  → {len(manifest['photos'])}/{len(targets)}장 저장, 매니페스트: {mpath}")
    return manifest


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="카드뉴스 배경 사진 수집")
    ap.add_argument("scripts", nargs="+", help="대본 JSON 경로")
    ap.add_argument("-o", "--out", default="out/photos", help="저장 루트")
    a = ap.parse_args()

    total, wanted = 0, 0
    for s in a.scripts:
        stem = os.path.splitext(os.path.basename(s))[0]
        print(f"\n=== {stem} ===")
        try:
            m = fetch_for_script(s, os.path.join(a.out, stem))
            total += len(m["photos"])
            wanted += m.get("wanted", 0)
        except Exception as e:
            print(f"  ✗ {stem} 처리 실패: {e}")

    print(f"\n총 {total}/{wanted}장 수집")
    # 일부만 받아져도 카드 생성은 진행한다 (사진 없는 슬라이드는 그래디언트 폴백)
    if total == 0:
        print("경고: 한 장도 받지 못했습니다. 그래디언트 배경으로 생성됩니다.")
    sys.exit(0)
