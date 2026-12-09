# -*- coding: utf-8 -*-
"""
backgrounds.py — 카드뉴스 배경 사진을 네이버 이미지 검색으로 미리 받아 둔다.

2026-12-09 지점장님 결정: 배경 사진은 네이버 이미지 검색에서 주제에 맞게 자동으로.
(저작권 위험을 설명드렸고 지점장님이 네이버 쪽을 고르셨다. 화면에 출처 확인 안내를 둔다.)

팀장용 페이지는 정적 페이지라 브라우저에서 네이버 API를 부를 수 없다(비밀 키가 드러나고
CORS 에 막힘). 그래서 주제별로 사진을 미리 받아 docs/vlog/bg/ 에 같은 출처로 둔다.
같은 출처라야 캔버스에 그린 뒤 PNG 로 저장할 수 있다.

이 저장소는 NAVER API HUB 를 쓴다(topics.py 와 같은 키·같은 방식).
결과: docs/vlog/bg/<주제id>_<n>.jpg, docs/vlog/bg/index.json
"""
import io
import json
import os
import re
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone

import requests
from PIL import Image

KST = timezone(timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "docs", "vlog", "library.json")
OUT = os.path.join(ROOT, "docs", "vlog", "bg")
HUB = "https://naverapihub.apigw.ntruss.com/search/v1/image"
UA = "Mozilla/5.0 (compatible; richup-cardnews/1.0)"
PER = 4                     # 주제마다 받아 둘 장 수
W, H = 1080, 1350           # 카드 크기
MIN_PX = 700

# 제목에 이런 말이 있으면 뺀다 — 자극적이거나 상품 광고·로고·글자 이미지일 가능성이 큰 것
DROP = re.compile(r"(사망|사고현장|시신|혈흔|로고|logo|배너|banner|광고|이벤트|포스터|"
                  r"카드뉴스|인포그래픽|도표|그래프|캡처|캡쳐|썸네일|일러스트|아이콘|"
                  r"보험사|삼성|한화|교보|DB|현대해상|KB|메리츠|롯데|흥국|동양|라이나|AIA|"
                  r"연예|배우|가수|아이돌|선수|대통령|의원|장관)", re.I)


def search(query, cid, csec, n=40):
    r = requests.get(HUB, timeout=20, headers={
        "X-NCP-APIGW-API-KEY-ID": cid, "X-NCP-APIGW-API-KEY": csec},
        params={"query": query, "display": n, "start": 1, "sort": "sim", "filter": "large"})
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code} {r.text[:200]}")
    out = []
    for it in r.json().get("items", []):
        title = re.sub(r"<.*?>", "", it.get("title", ""))
        if not it.get("link") or DROP.search(title):
            continue
        try:
            w, h = int(it.get("sizewidth") or 0), int(it.get("sizeheight") or 0)
        except ValueError:
            w = h = 0
        if w and h and (min(w, h) < MIN_PX or w / h > 2.2):
            continue                      # 너무 작거나 너무 납작한 것(배너) 제외
        out.append({"url": it["link"], "title": title, "page": it.get("link")})
    return out


def cover(im):
    im = im.convert("RGB")
    s = max(W / im.width, H / im.height)
    im = im.resize((max(W, round(im.width * s)), max(H, round(im.height * s))), Image.LANCZOS)
    l, t = (im.width - W) // 2, (im.height - H) // 2
    return im.crop((l, t, l + W, t + H))


def fetch(c):
    r = requests.get(c["url"], timeout=20, headers={"User-Agent": UA})
    r.raise_for_status()
    if len(r.content) < 15000:
        raise ValueError("too small")
    im = Image.open(io.BytesIO(r.content))
    if min(im.size) < MIN_PX:
        raise ValueError("low res")
    return cover(im)


def main():
    cid = os.environ.get("NAVER_CLIENT_ID", "").strip()
    csec = os.environ.get("NAVER_CLIENT_SECRET", "").strip()
    if not cid or not csec:
        print("NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 이 없습니다.")
        return 1
    lib = json.load(open(LIB, encoding="utf-8"))
    jobs = [(t["id"], t.get("bgq") or t["name"]) for t in lib["topics"]]
    jobs.append(("fallback", lib["fallback"].get("bgq") or "따뜻한 카페 상담"))
    os.makedirs(OUT, exist_ok=True)
    index, fails = {}, 0
    for tid, q in jobs:
        got = []
        try:
            cands = search(q, cid, csec)
        except Exception as e:
            print(f"[{tid}] 검색 실패: {e}")
            fails += 1
            continue
        for c in cands:
            if len(got) >= PER:
                break
            path = os.path.join(OUT, f"{tid}_{len(got) + 1}.jpg")
            try:
                fetch(c).save(path, "JPEG", quality=80, optimize=True, progressive=True)
            except Exception as e:
                print(f"  [{tid}] 건너뜀 {c['url'][:60]}: {e}")
                continue
            got.append({"file": f"bg/{tid}_{len(got) + 1}.jpg", "title": c["title"], "page": c["page"]})
        print(f"[{tid}] '{q}' → {len(got)}장")
        if got:
            index[tid] = got
    if not index:
        print("한 장도 받지 못했습니다.")
        return 1
    json.dump({"updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
               "note": "네이버 이미지 검색 결과입니다. 저작권은 원저작자에게 있습니다. 게시 전 출처를 확인하세요.",
               "items": index},
              open(os.path.join(OUT, "index.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
