# -*- coding: utf-8 -*-
"""Upload the rendered reel to the authenticated TikTok user's inbox as a draft.

Required scope: video.upload
The user completes caption/editing/publication from the TikTok inbox notification.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone

import requests

API_BASE = "https://open.tiktokapis.com/v2"
TOKEN = os.environ.get("TIKTOK_ACCESS_TOKEN", "")
OUT = os.path.join(os.path.dirname(__file__), "out", "published_tiktok.json")


def api(path, body):
    r = requests.post(
        f"{API_BASE}/{path}",
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json; charset=UTF-8",
        },
        json=body,
        timeout=60,
    )
    data = r.json()
    err = data.get("error", {})
    if r.status_code != 200 or err.get("code", "ok") != "ok":
        raise RuntimeError(f"{err.get('code', r.status_code)}: {err.get('message', r.text[:300])}")
    return data.get("data", {})


def init_file(path):
    size = os.path.getsize(path)
    return api("post/publish/inbox/video/init/", {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": size,
            "chunk_size": size,
            "total_chunk_count": 1,
        }
    })


def upload(path, url):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        r = requests.put(
            url,
            data=f,
            headers={
                "Content-Type": "video/mp4",
                "Content-Length": str(size),
                "Content-Range": f"bytes 0-{size - 1}/{size}",
            },
            timeout=300,
        )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"TikTok file upload failed: HTTP {r.status_code} {r.text[:200]}")


def wait_for_inbox(publish_id, timeout=300):
    started = time.time()
    last = ""
    while time.time() - started < timeout:
        data = api("post/publish/status/fetch/", {"publish_id": publish_id})
        status = data.get("status", "")
        if status != last:
            print(f"TikTok status: {status}")
            last = status
        if status in ("SEND_TO_USER_INBOX", "PUBLISH_COMPLETE"):
            return status
        if status == "FAILED":
            raise RuntimeError(data.get("fail_reason", "TikTok processing failed"))
        time.sleep(10)
    raise RuntimeError("TikTok processing timeout")


def record(video, publish_id, status):
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    items = []
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            items = json.load(f).get("items", [])
    items.append({
        "video": os.path.basename(video),
        "publish_id": publish_id,
        "status": status,
        "platform": "tiktok",
        "mode": "draft",
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
    })
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"items": items}, f, ensure_ascii=False, indent=2)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--video", required=True)
    args = p.parse_args()
    if not TOKEN:
        print("[SKIP] TIKTOK_ACCESS_TOKEN is not configured")
        return 2
    data = init_file(args.video)
    publish_id, upload_url = data.get("publish_id"), data.get("upload_url")
    if not publish_id or not upload_url:
        raise RuntimeError("TikTok did not return publish_id/upload_url")
    upload(args.video, upload_url)
    status = wait_for_inbox(publish_id)
    record(args.video, publish_id, status)
    print("TikTok draft upload completed. Open the TikTok inbox notification to finish posting.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
