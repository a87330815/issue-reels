# -*- coding: utf-8 -*-
"""
build_vlog.py — 설계사 브이로그 릴스 제작 엔진

사진·짧은 영상 4~6개가 든 폴더 하나를 받아 1080x1920 릴스 한 편을 만든다.

  1. 정렬팀   : 촬영 시각(사진 EXIF, 영상 creation_time, 파일명)으로 순서를 정한다.
  2. 자막팀   : "09:00 교육" 처럼 시각 + 활동 자막을 만든다.
                활동명 우선순위: labels.txt > 파일명 키워드 > AI 사진 판독(크레딧 있을 때) > 시각만
  3. 편집팀   : 사진은 천천히 확대(켄번스), 영상은 앞부분 최대 4초. 세로 9:16로 맞춘다.
                원본 영상 소리는 고객 목소리 노출을 막으려고 넣지 않는다.
  4. 음악팀   : assets/bgm 의 로열티프리 트랙 중 하나를 깔고 페이드 처리.
  5. 검수팀   : 얼굴 감지, 시각 정보 없음, 개수 부족 등을 기록. 경고가 있으면 승인 화면에 표시한다.

사용:
  python vlog/build_vlog.py <입력폴더> --out out/vlog/2026-12-09
  python vlog/build_vlog.py <입력폴더> --out ... --labels "09:00=교육,11:00=고객상담"

결과: <out>/reel.mp4, <out>/meta.json, <out>/cover.jpg
"""
import argparse
import base64
import glob
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BGM_DIR = os.path.join(ROOT, "assets", "bgm")
FACE_XML = os.path.join(ROOT, "assets", "cv", "haarcascade_frontalface_default.xml")
KST = timezone(timedelta(hours=9))

W, H, FPS = 1080, 1920, 30
PHOTO_SEC = 2.8
VIDEO_MAX_SEC = 4.0
VIDEO_MIN_SEC = 1.5
INTRO_SEC = 0  # 첫 장면 위에 제목을 얹으므로 별도 인트로 없음
SAFE_TOP, SAFE_BOT = 320, 520

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".webm"}

FONT_CANDIDATES = [
    os.environ.get("VLOG_FONT", ""),
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/tmp/fonts/NotoSansCJK.ttc",
]

# 파일명이나 labels.txt 에 이 단어가 있으면 그 활동으로 본다. 앞쪽이 우선.
KEYWORDS = [
    ("고객상담", ["상담", "고객", "미팅", "consult", "meeting"]),
    ("교육", ["교육", "강의", "세미나", "조회", "edu", "training"]),
    ("이동중", ["이동", "운전", "차", "지하철", "move", "drive"]),
    ("점심", ["점심", "lunch"]),
    ("저녁", ["저녁", "dinner"]),
    ("출근", ["출근"]),
    ("퇴근", ["퇴근"]),
    ("사무실 업무", ["사무실", "업무", "office", "서류"]),
    ("회의", ["회의"]),
    ("자기계발", ["공부", "독서", "운동"]),
]

ALLOWED_AI_LABELS = [k for k, _ in KEYWORDS] + ["카페", "준비"]


# ───────────────────────── 공통 ─────────────────────────

def font(size):
    for p in FONT_CANDIDATES:
        if p and os.path.exists(p):
            return ImageFont.truetype(p, size)
    sys.exit("[오류] 한글 폰트를 찾지 못했습니다 (fonts-noto-cjk 설치 필요)")


def run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr[-3000:])
        raise SystemExit(f"[오류] 명령 실패: {' '.join(cmd[:6])} ...")
    return r.stdout


def probe(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json",
               "-show_format", "-show_streams", path])
    return json.loads(out)


# ───────────────────────── 1. 정렬팀 ─────────────────────────

FNAME_PATTERNS = [
    # 20261209_093012, IMG_20261209_093012, KakaoTalk_20261209_093012123, Screenshot_20261209-093012
    re.compile(r"(20\d{2})(\d{2})(\d{2})[_\-\s]?(\d{2})(\d{2})(\d{2})"),
    # 2026-12-09 09.30.12 / 2026-12-09 at 09.30.12
    re.compile(r"(20\d{2})-(\d{2})-(\d{2})\D{1,4}(\d{2})[.:](\d{2})[.:](\d{2})"),
]


def time_from_name(name):
    for pat in FNAME_PATTERNS:
        m = pat.search(name)
        if m:
            try:
                return datetime(*map(int, m.groups()), tzinfo=KST)
            except ValueError:
                pass
    return None


def photo_time(path):
    try:
        img = Image.open(path)
        exif = img.getexif()
        sub = exif.get_ifd(0x8769) if exif else {}
        raw = sub.get(36867) or sub.get(36868) or exif.get(306)
        if raw:
            dt = datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S")
            off = sub.get(36881)  # OffsetTimeOriginal "+09:00"
            if off and re.match(r"[+-]\d{2}:\d{2}", str(off)):
                sign = 1 if str(off)[0] == "+" else -1
                hh, mm = map(int, str(off)[1:].split(":"))
                tz = timezone(sign * timedelta(hours=hh, minutes=mm))
                return dt.replace(tzinfo=tz).astimezone(KST), "exif"
            # 휴대폰 사진 EXIF 는 현지(한국) 시각
            return dt.replace(tzinfo=KST), "exif"
    except Exception:
        pass
    return None, None


def video_time(path):
    try:
        info = probe(path)
        tags = dict(info.get("format", {}).get("tags", {}))
        for s in info.get("streams", []):
            for k, v in s.get("tags", {}).items():
                tags.setdefault(k, v)
        # 아이폰: com.apple.quicktime.creationdate 는 현지 오프셋 포함
        apple = tags.get("com.apple.quicktime.creationdate")
        if apple:
            return datetime.fromisoformat(apple.replace("Z", "+00:00")).astimezone(KST), "meta"
        ct = tags.get("creation_time")
        if ct and not ct.startswith("1970") and not ct.startswith("1904"):
            # creation_time 은 UTC 로 기록된다
            dt = datetime.fromisoformat(ct.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(KST), "meta"
    except Exception:
        pass
    return None, None


def video_duration(path):
    info = probe(path)
    try:
        return float(info["format"]["duration"])
    except Exception:
        return VIDEO_MAX_SEC


def collect(in_dir):
    items = []
    files = sorted(f for f in glob.glob(os.path.join(in_dir, "*")) if os.path.isfile(f))
    for order, f in enumerate(files):
        ext = os.path.splitext(f)[1].lower()
        if ext in PHOTO_EXT:
            kind = "photo"
            t, src = photo_time(f)
        elif ext in VIDEO_EXT:
            kind = "video"
            t, src = video_time(f)
        else:
            continue
        if t is None:
            t = time_from_name(os.path.basename(f))
            src = "filename" if t else None
        items.append({"path": f, "name": os.path.basename(f), "kind": kind,
                      "time": t, "time_source": src or "none", "upload_order": order})
    # 시각이 있는 것은 시각순, 없는 것은 업로드(파일명) 순서로 뒤에 붙지 않고 앞 항목 사이에 유지
    timed = [i for i in items if i["time"]]
    if len(timed) == len(items):
        items.sort(key=lambda i: i["time"])
    else:
        # 시각 없는 항목은 바로 앞 항목의 시각을 물려받아 업로드 순서를 지킨다
        last = None
        for i in items:
            if i["time"]:
                last = i["time"]
            i["sort_key"] = (i["time"] or last or datetime.min.replace(tzinfo=KST))
        items.sort(key=lambda i: (i["sort_key"], i["upload_order"]))
    return items


# ───────────────────────── 2. 자막팀 ─────────────────────────

def label_from_text(text):
    low = text.lower()
    for label, words in KEYWORDS:
        if any(w.lower() in low for w in words):
            return label
    return None


def parse_labels_arg(s):
    """'09:00=교육,11:00=고객상담' 또는 '파일명=교육' → dict"""
    out = {}
    for part in re.split(r"[,\n]", s or ""):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def load_labels_file(in_dir):
    """입력 폴더의 labels.txt / 메모.txt. 한 줄에 하나: '파일명 = 활동' 또는 '09:00 = 활동' 또는 '1 = 활동'"""
    for n in ("labels.txt", "메모.txt", "memo.txt"):
        p = os.path.join(in_dir, n)
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                return parse_labels_arg(f.read())
    return {}


def ai_label(path, kind):
    """사진 한 장을 보고 활동을 고른다. 키가 없거나 실패하면 None."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or os.environ.get("VLOG_NO_AI"):
        return None, None
    try:
        import requests
        img = still_for(path, kind)
        img.thumbnail((768, 768))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=80)
        prompt = (
            "보험설계사의 하루 브이로그 사진이다. 이 장면의 활동을 아래 목록에서 하나만 골라 "
            "JSON 으로 답하라. 확신이 없으면 null.\n"
            f"목록: {', '.join(ALLOWED_AI_LABELS)}\n"
            "또 화면에 알아볼 수 있는 타인 얼굴, 서류·증권·화면 속 개인정보, 보험상품명·금액이 보이면 표시하라.\n"
            '형식: {"label": "...", "sensitive": ["..."]}'
        )
        r = requests.post(
            "https://api.anthropic.com/v1/messages",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                     "content-type": "application/json"},
            json={"model": os.environ.get("VLOG_AI_MODEL", "claude-haiku-5-5"),
                  "max_tokens": 200,
                  "messages": [{"role": "user", "content": [
                      {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                   "data": base64.b64encode(buf.getvalue()).decode()}},
                      {"type": "text", "text": prompt}]}]},
            timeout=60)
        if r.status_code != 200:
            print(f"  [AI 판독 건너뜀] HTTP {r.status_code}: {r.text[:160]}")
            return None, None
        text = "".join(b.get("text", "") for b in r.json().get("content", []))
        m = re.search(r"\{.*\}", text, re.S)
        data = json.loads(m.group(0)) if m else {}
        label = data.get("label")
        if label not in ALLOWED_AI_LABELS:
            label = None
        return label, data.get("sensitive") or []
    except Exception as e:  # 판독 실패는 제작을 막지 않는다
        print(f"  [AI 판독 건너뜀] {e}")
        return None, None


def assign_labels(items, in_dir, extra):
    table = {**load_labels_file(in_dir), **parse_labels_arg(extra)}
    for idx, it in enumerate(items, 1):
        hhmm = it["time"].strftime("%H:%M") if it["time"] else None
        stem = os.path.splitext(it["name"])[0]
        label, src = None, None
        for key in (it["name"], stem, hhmm, str(idx)):
            if key and key in table:
                label, src = table[key], "memo"
                break
        if not label:
            label = label_from_text(stem)
            src = "filename" if label else None
        if not label:
            label, sens = ai_label(it["path"], it["kind"])
            src = "ai" if label else None
            if sens:
                it.setdefault("warnings", []).append("AI 판독: " + ", ".join(map(str, sens)))
        it["label"] = label
        it["label_source"] = src or "none"
        it["caption_time"] = f"{it['time'].hour:02d}시" if it["time"] else ""
        if it["time"] and it["time"].minute:
            it["caption_time"] = f"{it['time'].hour:02d}:{it['time'].minute:02d}"
        it["caption"] = " ".join(x for x in (it["caption_time"], label) if x)


# ───────────────────────── 3. 편집팀 ─────────────────────────

def still_for(path, kind):
    if kind == "photo":
        try:
            import pillow_heif  # noqa: F401  HEIC 지원 (선택)
            pillow_heif.register_heif_opener()
        except Exception:
            pass
        return ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    tmp = tempfile.mktemp(suffix=".jpg")
    run(["ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", path, "-frames:v", "1", tmp])
    img = Image.open(tmp).convert("RGB")
    os.unlink(tmp)
    return img


def fit_vertical(img, w=W, h=H):
    """사진을 9:16 프레임에 맞춘다. 세로 사진은 꽉 채우고, 가로 사진은 흐린 배경 위에 얹는다."""
    ratio = img.width / img.height
    if ratio <= 0.75:  # 세로 사진: cover
        return ImageOps.fit(img, (w, h), Image.LANCZOS)
    bg = ImageOps.fit(img, (w, h), Image.LANCZOS).filter(ImageFilter.GaussianBlur(40))
    bg = Image.blend(bg, Image.new("RGB", (w, h), (0, 0, 0)), 0.35)
    fg = img.copy()
    fg.thumbnail((w, h), Image.LANCZOS)
    bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
    return bg


def caption_overlay(it, idx, total, title=None):
    """투명 PNG 자막. 시각은 크게, 활동은 둥근 배지로."""
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    # 하단을 살짝 어둡게 해서 자막 대비 확보
    grad = Image.new("L", (1, H))
    for y in range(H):
        a = 0 if y < H - 900 else int(150 * (y - (H - 900)) / 900)
        grad.putpixel((0, y), a)
    ov.paste((0, 0, 0, 255), (0, 0, W, H), grad.resize((W, H)))
    d = ImageDraw.Draw(ov)

    y_base = H - SAFE_BOT - 40
    badge_h = 0
    if it.get("label"):
        f_lab = font(72)
        lab = it["label"]
        bb = d.textbbox((0, 0), lab, font=f_lab)
        pw, badge_h = bb[2] - bb[0] + 70, 110
        x, y = 90, y_base - badge_h
        d.rounded_rectangle((x, y, x + pw, y + badge_h), radius=badge_h // 2,
                            fill=(255, 196, 0, 235))
        d.text((x + 35 - bb[0], y + 24 - bb[1]), lab, font=f_lab, fill=(20, 20, 20, 255))
    if it.get("caption_time"):
        f_time = font(150)
        t = it["caption_time"]
        bb = d.textbbox((0, 0), t, font=f_time)
        x = 90 - bb[0]
        y = y_base - badge_h - 30 - (bb[3] - bb[1]) - bb[1]
        d.text((x + 4, y + 4), t, font=f_time, fill=(0, 0, 0, 170))
        d.text((x, y), t, font=f_time, fill=(255, 255, 255, 255))
    # 진행 점
    dots_y = SAFE_TOP - 60
    for k in range(total):
        cx = W // 2 + (k - (total - 1) / 2) * 34
        r = 9 if k == idx else 6
        d.ellipse((cx - r, dots_y - r, cx + r, dots_y + r),
                  fill=(255, 255, 255, 240 if k == idx else 110))
    if title:
        f_title = font(64)
        bb = d.textbbox((0, 0), title, font=f_title)
        tx = (W - (bb[2] - bb[0])) // 2
        ty = SAFE_TOP + 10
        d.text((tx + 3, ty + 3), title, font=f_title, fill=(0, 0, 0, 170))
        d.text((tx, ty), title, font=f_title, fill=(255, 255, 255, 255))
    return ov


def render_segment(it, idx, total, work, title):
    ov_path = os.path.join(work, f"ov_{idx}.png")
    caption_overlay(it, idx, total, title if idx == 0 else None).save(ov_path)
    out = os.path.join(work, f"seg_{idx}.mp4")
    fade = "fade=t=in:st=0:d=0.25"
    if it["kind"] == "photo":
        frame = fit_vertical(still_for(it["path"], "photo"))
        fp = os.path.join(work, f"frame_{idx}.jpg")
        frame.resize((W * 2, H * 2), Image.LANCZOS).save(fp, quality=92)
        dur = PHOTO_SEC
        n = int(dur * FPS)
        zin = idx % 2 == 0
        z = f"min(1+0.0012*on,1.10)" if zin else f"max(1.10-0.0012*on,1.0)"
        vf = (f"[0:v]zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              f":d={n}:s={W}x{H}:fps={FPS},{fade},format=yuv420p[v0];"
              f"[v0][1:v]overlay=0:0,format=yuv420p[v]")
        cmd = ["ffmpeg", "-y", "-v", "error", "-loop", "1", "-t", f"{dur}", "-i", fp,
               "-i", ov_path, "-filter_complex", vf, "-map", "[v]", "-frames:v", str(n)]
    else:
        src_dur = video_duration(it["path"])
        dur = max(VIDEO_MIN_SEC, min(VIDEO_MAX_SEC, src_dur))
        vf = (f"[0:v]split[a][b];"
              f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"boxblur=30:2,eq=brightness=-0.12[bg];"
              f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
              f"[bg][fg]overlay=(W-w)/2:(H-h)/2,fps={FPS},{fade},setsar=1[v0];"
              f"[v0][1:v]overlay=0:0,format=yuv420p[v]")
        cmd = ["ffmpeg", "-y", "-v", "error", "-t", f"{dur}", "-i", it["path"],
               "-i", ov_path, "-filter_complex", vf, "-map", "[v]", "-an", "-t", f"{dur}"]
    cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-r", str(FPS), out]
    run(cmd)
    it["duration"] = round(dur, 2)
    return out


# ───────────────────────── 4. 음악팀 ─────────────────────────

def pick_bgm(seed):
    tracks = sorted(glob.glob(os.path.join(BGM_DIR, "*.mp3")) +
                    glob.glob(os.path.join(BGM_DIR, "*.m4a")) +
                    glob.glob(os.path.join(BGM_DIR, "*.wav")))
    vlog_tracks = [t for t in tracks if os.path.basename(t).startswith("vlog_")]
    pool = vlog_tracks or tracks
    if not pool:
        return None
    return random.Random(seed).choice(pool)


# ───────────────────────── 5. 검수팀 ─────────────────────────

def face_check(it):
    try:
        import cv2
        import numpy as np
    except Exception:
        return None
    try:
        img = still_for(it["path"], it["kind"])
        img.thumbnail((1280, 1280))
        gray = cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)
        cascade = cv2.CascadeClassifier(FACE_XML)
        faces = cascade.detectMultiScale(gray, scaleFactor=1.1,
                                         minNeighbors=6, minSize=(60, 60))
        return len(faces)
    except Exception as e:  # 얼굴 감지 실패는 제작을 막지 않는다
        print(f"  [얼굴 감지 건너뜀] {e}")
        return None


def qa(items):
    warnings = []
    if not 3 <= len(items) <= 8:
        warnings.append(f"사진·영상 개수 {len(items)}개 (권장 4~6개)")
    for i, it in enumerate(items, 1):
        w = it.setdefault("warnings", [])
        if it["time_source"] == "none":
            w.append("촬영 시각 정보 없음 — 업로드 순서로 배치, 자막에 시각 생략")
        if not it.get("label"):
            w.append("활동명 없음 — 시각만 표시 (메모로 지정 가능)")
        n = face_check(it)
        it["faces"] = n
        if n and n >= 2:
            w.append(f"얼굴 {n}명 감지 — 고객 얼굴이면 게시 전 확인 필요")
        if it.get("label") == "고객상담":
            w.append("고객상담 장면 — 고객 얼굴·서류·상품명 노출 여부 확인 필요")
        for x in w:
            warnings.append(f"{i}번({it['name']}): {x}")
    return warnings


# ───────────────────────── 조립 ─────────────────────────

def build(in_dir, out_dir, labels="", title=None, seed=None, no_bgm=False):
    items = collect(in_dir)
    if not items:
        raise SystemExit(f"[오류] {in_dir} 에 사진·영상이 없습니다")
    print(f"[정렬] {len(items)}개")
    assign_labels(items, in_dir, labels)
    for i, it in enumerate(items, 1):
        t = it["time"].strftime("%m-%d %H:%M") if it["time"] else "시각없음"
        print(f"  {i}. {t} ({it['time_source']}) {it['kind']:5s} {it['name']}  →  「{it['caption']}」 [{it['label_source']}]")

    day = next((it["time"] for it in items if it["time"]), datetime.now(KST))
    if title is None:
        title = f"설계사의 하루 · {day.month}월 {day.day}일"

    os.makedirs(out_dir, exist_ok=True)
    work = tempfile.mkdtemp(prefix="vlog_")
    try:
        segs = [render_segment(it, i, len(items), work, title) for i, it in enumerate(items)]
        lst = os.path.join(work, "list.txt")
        with open(lst, "w") as f:
            for s in segs:
                f.write(f"file '{s}'\n")
        silent = os.path.join(work, "silent.mp4")
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
             "-c", "copy", silent])
        total = sum(it["duration"] for it in items)
        out_mp4 = os.path.join(out_dir, "reel.mp4")
        bgm = None if no_bgm else pick_bgm(seed or day.strftime("%Y%m%d"))
        if bgm:
            fo = max(0.0, total - 1.5)
            run(["ffmpeg", "-y", "-v", "error", "-i", silent, "-stream_loop", "-1", "-i", bgm,
                 "-filter_complex",
                 f"[1:a]atrim=0:{total},afade=t=in:st=0:d=0.8,afade=t=out:st={fo}:d=1.5,"
                 f"volume=0.55[a]",
                 "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
                 "-shortest", "-movflags", "+faststart", out_mp4])
        else:
            run(["ffmpeg", "-y", "-v", "error", "-i", silent, "-c", "copy",
                 "-movflags", "+faststart", out_mp4])
        # 커버: 첫 장면 자막 포함 프레임
        run(["ffmpeg", "-y", "-v", "error", "-ss", "1.0", "-i", out_mp4, "-frames:v", "1",
             "-q:v", "3", os.path.join(out_dir, "cover.jpg")])
    finally:
        shutil.rmtree(work, ignore_errors=True)

    warnings = qa(items)
    meta = {
        "account": "advisor_vlog",
        "date": day.strftime("%Y-%m-%d"),
        "title": title,
        "duration": round(total, 2),
        "bgm": os.path.basename(bgm) if bgm else None,
        "items": [{k: (v.isoformat() if isinstance(v, datetime) else v)
                   for k, v in it.items() if k not in ("path", "sort_key")} for it in items],
        "warnings": warnings,
        "status": "승인 대기",
        "built_at": datetime.now(KST).isoformat(timespec="seconds"),
    }
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    print(f"[완성] {out_mp4} ({total:.1f}초, 음악 {meta['bgm']})")
    for w in warnings:
        print(f"  [검수] {w}")
    return meta


def main():
    ap = argparse.ArgumentParser(description="설계사 브이로그 릴스 제작")
    ap.add_argument("input", help="사진·영상 폴더")
    ap.add_argument("--out", required=True)
    ap.add_argument("--labels", default="", help="'09:00=교육,11:00=고객상담' 또는 '1=교육'")
    ap.add_argument("--title", default=None)
    ap.add_argument("--no-bgm", action="store_true")
    a = ap.parse_args()
    build(a.input, a.out, a.labels, a.title, no_bgm=a.no_bgm)


if __name__ == "__main__":
    main()
