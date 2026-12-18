# -*- coding: utf-8 -*-
"""2026-12-12~17 YouTube 토큰 만료로 YouTube에만 실패한 릴스를 Shorts로 재게시.

대상과 영상 URL은 out/published.json(Instagram 발행 기록)에서 가져온다.
결과는 out/youtube_backfill_20261218.json에 누적하고, 이미 성공한 항목은 건너뛴다.
YouTube 업로드 할당량에 걸리면 즉시 멈춘다(다음 날 다시 실행).
"""
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import publish_youtube  # noqa: E402

TARGETS = [
    "20261205_01_오해정정",
    "20261204_04_숫자훅",
    "20261204_03_숫자훅",
    "20261204_01_오해정정",
    "0000_fallback_tax_receipt",
    "0000_fallback_subscription",
    "0000_fallback_pension",
    "0000_fallback_insurance",
    "0000_fallback_fx",
    "0000_fallback_fund_fee",
]
RESULT = os.path.join("out", "youtube_backfill_20261218.json")
FALLBACK = os.path.join("scripts", "youtube_backfill_fallback_scripts.json")
QUOTA_REASONS = ("quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded",
                 "rateLimitExceeded", "exceeded your quota", "exceeded the number of videos")


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(results):
    with open(RESULT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)


def main():
    only = [s.strip() for s in os.environ.get("ONLY", "").split(",") if s.strip()]
    ig = {row["name"]: row for row in load("out/published.json", {}).get("items", [])}
    fallback = load(FALLBACK, {})
    results = load(RESULT, {})
    tmp = tempfile.mkdtemp()
    ok = fail = 0
    for stem in TARGETS:
        if only and stem not in only:
            continue
        if results.get(stem, {}).get("status") == "success":
            print(f"[건너뜀] {stem} 이미 재게시됨 {results[stem]['url']}")
            continue
        row = ig.get(stem)
        if not row:
            results[stem] = {"status": "failure", "error": "Instagram 발행 기록 없음"}
            fail += 1
            continue
        url = row["video_url"]
        tag = url.split("/download/")[1].split("/")[0]
        asset = url.rsplit("/", 1)[1]
        video = os.path.join(tmp, asset)
        script_path = os.path.join("out", "scripts", stem + ".json")
        if not os.path.isfile(script_path):
            if stem not in fallback:
                results[stem] = {"status": "failure", "error": "대본 없음"}
                fail += 1
                continue
            script_path = os.path.join(tmp, stem + ".json")
            with open(script_path, "w", encoding="utf-8") as f:
                json.dump(fallback[stem], f, ensure_ascii=False)
        try:
            subprocess.run(["gh", "release", "download", tag, "-p", asset,
                            "-D", tmp, "--clobber",
                            "-R", os.environ.get("GITHUB_REPOSITORY", "a87330815/issue-reels")],
                           check=True)
            title, description = publish_youtube.metadata_from_script(script_path)
            print(f"\n=== {stem} → {title}")
            resp = publish_youtube.upload(video, title, description, privacy="public")
            vid = resp.get("id")
            results[stem] = {"status": "success", "video_id": vid,
                             "url": f"https://youtu.be/{vid}",
                             "shorts_url": f"https://www.youtube.com/shorts/{vid}",
                             "title": title[:100],
                             "instagram": (row.get("verification") or {}).get("permalink")}
            ok += 1
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            results[stem] = {"status": "failure", "error": msg[:500]}
            fail += 1
            print(f"[오류] {stem}: {msg}")
            if any(r in msg for r in QUOTA_REASONS):
                results[stem]["status"] = "quota"
                print("YouTube 업로드 할당량 초과 — 남은 항목은 다음 실행에서 처리합니다")
                save(results)
                break
        finally:
            if os.path.exists(video):
                os.remove(video)
        save(results)
    save(results)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    pending = [s for s in TARGETS if results.get(s, {}).get("status") != "success"]
    print(f"\n이번 실행 성공 {ok}건, 실패 {fail}건, 남은 항목 {len(pending)}건: {pending}")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
