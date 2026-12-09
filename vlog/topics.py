# -*- coding: utf-8 -*-
"""
topics.py — 네이버 검색 API로 카드뉴스 소재 후보를 모은다.

보험·생활경제 쪽에서 요즘 사람들이 많이 찾는 이야기를 제목만 긁어 온다.
**기사 본문과 사진은 가져오지 않는다.** 표현은 저작권 대상이므로
제목은 "무슨 이야기가 도는지" 보는 용도로만 쓰고, 카드뉴스 문장은 새로 쓴다.

이 저장소는 **NAVER API HUB**(naverapihub.apigw.ntruss.com)를 쓴다.
collect_issues.py 와 같은 키·같은 방식이다. 인증 헤더가 X-NCP-APIGW-* 라서
예전 openapi.naver.com 방식(X-Naver-Client-*)으로 부르면 401이 난다.
저장소 Secrets의 NAVER_CLIENT_ID, NAVER_CLIENT_SECRET 을 그대로 쓴다.

결과: docs/vlog/topics.json
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                   "docs", "vlog", "topics.json")

# 검색어 묶음. 라벨은 화면에 그대로 보인다.
QUERIES = [
    ("보험", ["실손보험", "보험금 청구", "보험 해지", "자동차보험"]),
    ("생활경제", ["연말정산", "건강보험료", "국민연금", "병원비"]),
    ("건강·의료", ["건강검진", "의료비", "병원 진료", "건강보험"]),
]

# 제목에 이런 말이 들어가면 뺀다. 자극적이거나 광고이거나 특정 상품 홍보인 것들.
DROP = re.compile(
    r"(사망|숨진|살인|성폭|마약|소송 승소|단독 입수|충격|경악|발칵|"
    r"출시|런칭|이벤트|특판|무료 증정|당첨|할인|쿠폰|프로모션|"
    r"주가|상한가|코인|분양|청약 경쟁률)")

TAG = re.compile(r"</?b>")


def clean(t):
    t = TAG.sub("", t)
    for a, b in (("&quot;", '"'), ("&amp;", "&"), ("&lt;", "<"),
                 ("&gt;", ">"), ("&apos;", "'"), ("&#39;", "'")):
        t = t.replace(a, b)
    return t.strip()


HUB = "https://naverapihub.apigw.ntruss.com/search/v1"


def search(kind, query, cid, csec, display=10):
    url = (f"{HUB}/{kind}?query={urllib.parse.quote(query)}"
           f"&display={display}&start=1&sort=date&format=json")
    req = urllib.request.Request(url, headers={
        "X-NCP-APIGW-API-KEY-ID": cid,
        "X-NCP-APIGW-API-KEY": csec,
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r).get("items", [])
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        raise RuntimeError(f"HTTP {e.code} {body}") from None


def main():
    cid = os.environ.get("NAVER_CLIENT_ID")
    csec = os.environ.get("NAVER_CLIENT_SECRET")
    if not cid or not csec:
        sys.exit("[오류] NAVER_CLIENT_ID / NAVER_CLIENT_SECRET 가 없습니다. "
                 "저장소 Secrets에 등록해 주세요.")

    cutoff = datetime.now(KST) - timedelta(days=14)
    groups = []
    seen = set()
    errors = []

    for label, queries in QUERIES:
        items = []
        for q in queries:
            try:
                raw = search("news", q, cid, csec)
            except Exception as e:
                errors.append(f"{q}: {e}")
                continue
            for it in raw:
                title = clean(it.get("title", ""))
                if not title or DROP.search(title):
                    continue
                key = re.sub(r"[^가-힣a-zA-Z]", "", title)[:18]
                if not key or key in seen:
                    continue
                try:
                    when = datetime.strptime(it.get("pubDate", ""),
                                             "%a, %d %b %Y %H:%M:%S %z")
                except ValueError:
                    when = None
                if when and when < cutoff:
                    continue
                seen.add(key)
                items.append({
                    "title": title,
                    "query": q,
                    "link": it.get("originallink") or it.get("link", ""),
                    "date": when.astimezone(KST).strftime("%Y-%m-%d") if when else "",
                })
            time.sleep(0.2)
        items.sort(key=lambda x: x["date"], reverse=True)
        groups.append({"label": label, "items": items[:8]})

    data = {
        "updated": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        "note": "소재를 고르는 용도입니다. 기사 제목과 문장을 그대로 옮겨 쓰지 않습니다.",
        "groups": groups,
    }
    if errors:
        data["errors"] = errors

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    total = sum(len(g["items"]) for g in groups)
    print(f"[완료] {total}건 → {OUT}")
    for g in groups:
        print(f"  {g['label']}: {len(g['items'])}건")
    for e in errors:
        print(f"  [실패] {e}")
    if total == 0:
        sys.exit("[오류] 한 건도 모으지 못했습니다. 키와 검색 API 사용 설정을 확인해 주세요.")


if __name__ == "__main__":
    main()
