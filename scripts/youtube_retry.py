# -*- coding: utf-8 -*-
"""YouTube 게시에 실패한 릴스를 한꺼번에 YouTube Shorts로 재게시한다.

목록 파일(JSON 배열)의 각 항목: {"stem": "...", "video_url": "..."}
- 대본 JSON은 out/scripts/<stem>.json 을 쓴다.
- 채널 최근 업로드(최대 50개)에 같은 제목이 이미 있으면 건너뛴다.
- 결과는 --out 파일에 기록한다. 실패해도 다음 항목을 계속 진행한다.
"""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import publish_youtube as pyt  # noqa: E402


def recent_titles(yt):
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    res = yt.playlistItems().list(part="snippet", playlistId=uploads, maxResults=50).execute()
    return {i["snippet"]["title"].strip(): i["snippet"]["resourceId"]["videoId"] for i in res.get("items", [])}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--list", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--privacy", default="public")
    a = p.parse_args()

    items = json.load(open(a.list, encoding="utf-8"))
    yt = pyt.youtube()
    existing = recent_titles(yt)
    print(f"채널 최근 업로드 {len(existing)}개 확인")
    results = []
    for it in items:
        stem, url = it["stem"], it["video_url"]
        script = f"out/scripts/{stem}.json"
        rec = {"stem": stem, "video_url": url}
        try:
            title, desc = pyt.metadata_from_script(script)
            rec["title"] = title
            if title[:100].strip() in existing:
                rec.update(status="skipped_duplicate", url=f"https://youtu.be/{existing[title[:100].strip()]}")
                print(f"[건너뜀] 이미 채널에 있음: {title}")
            else:
                video = f"out/reels/{stem}.mp4"
                os.makedirs("out/reels", exist_ok=True)
                subprocess.run(["curl", "-fsSL", "--retry", "3", url, "-o", video], check=True)
                resp = pyt.upload(video, title, desc, privacy=a.privacy)
                rec.update(status="published", video_id=resp.get("id"), url=f"https://youtu.be/{resp.get('id')}")
                print(f"[성공] {title} -> {rec['url']}")
        except Exception as e:  # noqa: BLE001
            rec.update(status="failed", error=str(e)[:500])
            print(f"[실패] {stem}: {e}")
        results.append(rec)
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
    ok = sum(r["status"] == "published" for r in results)
    print(f"요약: 성공 {ok} / 건너뜀 {sum(r['status']=='skipped_duplicate' for r in results)} / 실패 {sum(r['status']=='failed' for r in results)}")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    sys.exit(0 if all(r["status"] != "failed" for r in results) else 1)


if __name__ == "__main__":
    main()
