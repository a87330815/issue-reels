# -*- coding: utf-8 -*-
"""
render_reels.py — 카드뉴스 이미지 + TTS → 릴스 영상(mp4) 합성

사용:
  python render_reels.py out/scripts/news_001.json
  python render_reels.py out/scripts/news_001.json --cards out/cards_001 --voice ko-KR-HyunsuMultilingualNeural
  python render_reels.py out/scripts/news_001.json --no-tts   # 이미지만으로 영상 (무음)
"""
import argparse
import asyncio
import json
import glob
import os
import random
import re
import subprocess
import sys
import tempfile

# edge-tts의 한국어 음성은 셋뿐이고 남성은 둘이다. 실제로 재보니
# Hyunsu가 142Hz, InJoon이 168Hz로 Hyunsu 쪽이 낮다. 이름만 보고
# InJoon을 성우 목소리로 골랐다가 오히려 높아졌다.
DEFAULT_VOICE = "ko-KR-HyunsuMultilingualNeural"
# 대안: ko-KR-InJoonNeural(남, 더 높음), ko-KR-SunHiNeural(여)
# 릴스 최적 길이는 25~35초. TTS를 25% 빠르게 하고 여유 패딩을 줄인다.
# 기본 속도(6자/초) × 1.25 = 7.5자/초. 정보 전달에 맞는 속도.
DEFAULT_RATE = "+25%"
# 장면당 기본 표시 시간 (TTS 없을 때)
DEFAULT_DURATION = 3.5
# 커버·아웃트로 최소 표시 시간
MIN_COVER_SEC = 2.5
# 페이드 전환
FADE_MS = 300
# 출력 해상도 (9:16 세로 릴스)
W, H = 1080, 1920
# BGM 설정
BGM_DIR = os.path.join(os.path.dirname(__file__), "assets", "bgm")
BGM_VOLUME = 0.08  # TTS 대비 BGM 볼륨 (0.08 = -22dB 정도, 나레이션 방해 안 됨)


def load_script(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def card_images(card_dir):
    """카드 PNG를 순서대로."""
    files = sorted(glob.glob(os.path.join(card_dir, "*.png")))
    if not files:
        raise SystemExit(f"카드 이미지가 없습니다: {card_dir}")
    return files


def narrations(script):
    """대본에서 나레이션 텍스트 추출. 커버는 커버 lines(훅), 아웃트로는 고정 멘트."""
    texts = []
    # 커버 — cover.lines가 있으면 그걸 TTS로 읽는다 (카드에 보이는 훅과 동일).
    # 태그(<r>...</r> 등)는 제거해서 순수 텍스트만 넘긴다.
    cover = script.get("cover", {})
    cover_lines = cover.get("lines", [])
    if cover_lines:
        clean = re.sub(r"</?[a-z]+>", "", " ".join(cover_lines))
        texts.append(clean.strip())
    else:
        texts.append(script.get("title", ""))
    # 본문 장면
    for sc in script.get("scenes", []):
        texts.append(sc.get("narration", sc.get("subtitle", "")))
    return texts


# 음성마다 원래 음높이가 다르다. 실측치는 Hyunsu 142Hz, InJoon 168Hz,
# SunHi 201Hz다. 성우 구간은 남성 110~130Hz, 여성 180~220Hz이므로
# 남성은 피치를 내려야 하고 여성은 이미 범위 안이라 거의 손대지 않는다.
# EQ도 음역이 달라 그대로 쓸 수 없다. 남성용 120Hz 보강은 여성 기본
# 주파수 아래라 울림이 아니라 잡음만 키운다.
VOICE_PROFILES = {
    "male": {
        "pitch": 0.88,                    # 142Hz → 125Hz
        "eq": ("equalizer=f=120:t=h:w=100:g=2.5,"     # 저음 두께 — 성우의 울림
               "equalizer=f=300:t=h:w=200:g=1.5,"     # 중저음 바디감
               "equalizer=f=1000:t=h:w=600:g=-1.5,"   # 답답한 중음 덜어내기
               "equalizer=f=4000:t=h:w=1500:g=2,"),   # 자음 또렷하게
    },
    "female": {
        "pitch": 0.97,                    # 201Hz → 195Hz, 살짝만 눌러 차분하게
        "eq": ("equalizer=f=250:t=h:w=150:g=2,"       # 가슴 울림 — 여성 성우의 두께
               "equalizer=f=800:t=h:w=500:g=-1,"      # 먹먹한 중음만 살짝
               "equalizer=f=3500:t=h:w=1200:g=1.5,"   # 딕션 (남성보다 약하게)
               "equalizer=f=7000:t=h:w=2000:g=1,"),   # 공기감
    },
}

# 음성 이름으로 프로필을 고른다. edge-tts 한국어는 셋뿐이다.
FEMALE_VOICES = {"ko-KR-SunHiNeural"}

# ── 프리셋 ───────────────────────────────────────────────────────────
# 음성 3개뿐이라도 피치·속도·EQ 조합을 바꾸면 성격이 달라진다.
# 이름을 붙여두면 매번 코드를 고치지 않고 골라 쓸 수 있다.
#
# 한계를 분명히 해둔다. edge-tts는 감정 연기를 하지 않는 평탄한 낭독이다.
# 다큐·앵커처럼 차분한 톤은 잘 나오지만, 만화 캐릭터처럼 연기가 필요한
# 목소리는 피치를 올려도 "빨라진 낭독"이 될 뿐 캐릭터가 되지 않는다.
# 그쪽이 필요하면 감정 표현을 지원하는 유료 엔진을 써야 한다.
PRESETS = {
    "이슈남": {   # 현재 기본값. 또렷하고 빠른 정보 전달
        "voice": "ko-KR-HyunsuMultilingualNeural", "pitch": 0.88, "rate": "+20%",
        "eq": ("equalizer=f=120:t=h:w=100:g=2.5,equalizer=f=300:t=h:w=200:g=1.5,"
               "equalizer=f=1000:t=h:w=600:g=-1.5,equalizer=f=4000:t=h:w=1500:g=2,"),
        "desc": "또렷하고 빠른 남성 — 정보 전달용 (기본)",
    },
    "다큐": {     # TV 다큐멘터리 내레이션. 낮고 느리게
        "voice": "ko-KR-HyunsuMultilingualNeural", "pitch": 0.80, "rate": "-5%",
        "eq": ("equalizer=f=100:t=h:w=90:g=4,equalizer=f=250:t=h:w=200:g=2,"
               "equalizer=f=1200:t=h:w=800:g=-2,equalizer=f=3500:t=h:w=1200:g=1.5,"),
        "desc": "낮고 묵직한 다큐 내레이션 — TV 자연다큐 톤",
    },
    "앵커": {     # 뉴스 앵커. 중간 음높이에 딕션 강조
        "voice": "ko-KR-InJoonNeural", "pitch": 0.90, "rate": "+10%",
        "eq": ("equalizer=f=150:t=h:w=120:g=1.5,equalizer=f=1000:t=h:w=600:g=-1,"
               "equalizer=f=4500:t=h:w=1500:g=3,"),
        "desc": "뉴스 앵커 — 또박또박한 전달",
    },
    "예고편": {   # 영화 예고편. 아주 낮고 울림 크게
        "voice": "ko-KR-HyunsuMultilingualNeural", "pitch": 0.72, "rate": "-10%",
        "eq": ("equalizer=f=85:t=h:w=80:g=5,equalizer=f=200:t=h:w=180:g=3,"
               "equalizer=f=1500:t=h:w=1000:g=-3,equalizer=f=3000:t=h:w=1000:g=1,"),
        "desc": "영화 예고편 — 아주 낮고 극적인 울림",
    },
    "차분녀": {   # 차분한 여성 내레이션
        "voice": "ko-KR-SunHiNeural", "pitch": 0.97, "rate": "+15%",
        "eq": ("equalizer=f=250:t=h:w=150:g=2,equalizer=f=800:t=h:w=500:g=-1,"
               "equalizer=f=3500:t=h:w=1200:g=1.5,equalizer=f=7000:t=h:w=2000:g=1,"),
        "desc": "차분한 여성 성우 — 정보 전달용",
    },
    "발랄녀": {   # 밝고 빠른 리포터
        "voice": "ko-KR-SunHiNeural", "pitch": 1.06, "rate": "+25%",
        "eq": ("equalizer=f=400:t=h:w=300:g=1,equalizer=f=3000:t=h:w=1500:g=2,"
               "equalizer=f=8000:t=h:w=2500:g=2,"),
        "desc": "밝고 빠른 여성 리포터 — 가벼운 정보용",
    },
    "캐릭터": {   # 만화풍. 한계가 뚜렷하니 샘플로 판단할 것
        "voice": "ko-KR-SunHiNeural", "pitch": 1.18, "rate": "+30%",
        "eq": ("equalizer=f=500:t=h:w=400:g=2,equalizer=f=2500:t=h:w=1500:g=3,"
               "equalizer=f=9000:t=h:w=3000:g=2,"),
        "desc": "만화풍 높은 톤 — 연기가 아니라 음높이만 올린 것이라 한계가 있음",
    },
}


def voice_profile(voice, preset=None):
    """프리셋이 있으면 그 설정을, 없으면 음성 성별에 맞는 기본값을 쓴다."""
    if preset and preset in PRESETS:
        return PRESETS[preset]
    return VOICE_PROFILES["female" if voice in FEMALE_VOICES else "male"]


def parse_preset_pool(spec):
    """쉼표로 묶인 프리셋 목록을 리스트로. 빈 값이면 None."""
    if not spec:
        return None
    names = [n.strip() for n in spec.split(",") if n.strip()]
    unknown = [n for n in names if n not in PRESETS]
    if unknown:
        raise SystemExit(f"없는 프리셋: {', '.join(unknown)}\n"
                         f"가능: {', '.join(PRESETS)}")
    return names or None


def pick_preset(pool, stem):
    """목록에서 하나를 고른다.

    대본 이름으로 난수를 고정한다. 같은 대본을 다시 렌더해도 같은 목소리가
    나와야 수정본을 올릴 때 목소리가 바뀌어 당황하는 일이 없다. 대본이
    달라지면 자연히 다른 목소리가 걸린다.
    """
    if not pool:
        return None
    if len(pool) == 1:
        return pool[0]
    return random.Random(stem).choice(pool)


def scene_presets(pool, stem, count, alternate):
    """장면마다 쓸 프리셋을 정한다.

    alternate면 목록을 번갈아 돌려 한 영상 안에서 목소리가 교대한다.
    두 사람이 주고받는 느낌이 나서 정보 전달에 리듬이 생긴다.
    아니면 영상 전체가 한 목소리다.
    """
    if not pool:
        return [None] * count
    if not alternate:
        return [pick_preset(pool, stem)] * count
    # 시작 목소리도 대본에 따라 달라지게 해서 영상마다 첫인상이 바뀌도록 한다.
    offset = random.Random(stem).randrange(len(pool))
    return [pool[(i + offset) % len(pool)] for i in range(count)]


def audio_rate(path):
    """오디오의 실제 샘플레이트. asetrate에 이 값을 써야 한다."""
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=sample_rate", "-of", "csv=p=0", path],
        capture_output=True, text=True,
    )
    try:
        return int(r.stdout.strip())
    except ValueError:
        return 24000          # edge-tts 기본값


def post_process_voice(src, dst, voice=DEFAULT_VOICE, preset=None):
    """성우 톤 후처리.

    성우 목소리는 세 가지가 다르다. 첫째 음높이가 제자리에 있고, 둘째
    소리 크기가 일정하며(컴프레서), 셋째 울림에 두께가 있고 말소리는
    또렷하다. 피치만 만지면 억지로 눌러 놓은 소리가 나므로 함께 잡는다.
    """
    prof = voice_profile(voice, preset)
    pitch = prof["pitch"]
    # asetrate는 "이 파일을 이 샘플레이트로 읽으라"는 뜻이라, 원본 레이트를
    # 그대로 넣어야 의도한 배수만큼만 바뀐다. 앞서 24kHz 파일에 44100을
    # 박아 넣어 피치가 1.8배로 치솟았고, 그래서 목소리가 얇게 들렸다.
    sr = audio_rate(src)
    af = (
        f"asetrate={sr}*{pitch},aresample={sr},"        # 피치 조정 (속도도 함께 변함)
        f"atempo={1 / pitch:.4f},"                       # 속도는 원래대로
        + prof["eq"] +
        "acompressor=threshold=-18dB:ratio=3:attack=8:release=180:makeup=2,"
        "loudnorm=I=-15:TP=-1.5:LRA=9"                   # 방송 수준 음량·다이내믹
    )
    subprocess.run(
        ["ffmpeg", "-y", "-i", src, "-af", af, "-c:a", "libmp3lame", "-q:a", "2", dst],
        capture_output=True, check=True
    )


# 2026-12-14 지점장님이 정해 주신 쫌봐봐 기본 목소리.
# Voice ID는 비밀값이 아니라서 코드에 둔다. 시크릿
# ELEVENLABS_VOICE_ID_MALE / _FEMALE 을 넣으면 그 값이 우선한다.
EL_VOICE_MALE = "iWLjl1zCuqXRkW6494ve"
EL_VOICE_FEMALE = "Eoy5HdTKE6FvmPdFQzHN"


def _el_voice_id(female=False):
    """성별에 맞는 ElevenLabs Voice ID.

    시크릿 ELEVENLABS_VOICE_ID_MALE / _FEMALE → 위 기본값 순으로 쓴다.
    기본값을 비우면 예전 단일 시크릿 ELEVENLABS_VOICE_ID, 그다음 반대
    성별 ID로 내려간다.
    """
    male = (os.environ.get("ELEVENLABS_VOICE_ID_MALE", "").strip()
            or EL_VOICE_MALE)
    fem = (os.environ.get("ELEVENLABS_VOICE_ID_FEMALE", "").strip()
           or EL_VOICE_FEMALE)
    legacy = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    first = fem if female else male
    other = male if female else fem
    return first or legacy or other


def _synth_elevenlabs(text, path, voice_id=None):
    """ElevenLabs API로 음성 생성. 성공 True / 실패 False."""
    api_key = os.environ.get("ELEVENLABS_API_KEY", "")
    if voice_id is None:
        voice_id = _el_voice_id()
    if not api_key or not voice_id:
        return False
    try:
        from elevenlabs.client import ElevenLabs
        client = ElevenLabs(api_key=api_key)
        # 2026-12-04: eleven_v3 → eleven_multilingual_v2.
        # 이 보이스(Borungza Hwang, accent=gyeongsang)는 multilingual_v2로
        # 학습된 전문 클론이라 v3로 부르면 억양이 사라진다. 리치업지점
        # 저장소(contentagent/voice.py)가 쓰는 값과 같게 맞췄다. 되돌리지 말 것.
        model = os.environ.get("ELEVENLABS_MODEL", "eleven_multilingual_v2")
        audio_iter = client.text_to_speech.convert(
            text=text,
            voice_id=voice_id,
            model_id=model,
            output_format="mp3_44100_128",
            # 2026-12-04: voice_settings를 보내지 않는다.
            # 보내면 ElevenLabs가 보이스에 저장된 설정을 덮어쓴다. 이 보이스
            # (accent: gyeongsang)의 저장값은 stability 0.78 / style 0.0인데,
            # 기존 코드가 stability 0.3 / style 0.6으로 덮어써서 모델이 억양을
            # 새로 지어내 경상 억양이 날아갔다. 리치업 영상은 저장값 그대로
            # 나가서 억양이 살아 있었다. 되돌리지 말 것.
        )
        with open(path, "wb") as f:
            for chunk in audio_iter:
                f.write(chunk)
        return os.path.exists(path) and os.path.getsize(path) > 1000
    except Exception as e:
        print(f"  [경고] ElevenLabs TTS 실패: {e}")
        return False


_el_available = None

def _check_elevenlabs():
    """ElevenLabs 사용 가능 여부 (세션 내 캐시)."""
    global _el_available
    if _el_available is not None:
        return _el_available
    api_key = os.environ.get("ELEVENLABS_API_KEY", "")
    voice_id = _el_voice_id(False) or _el_voice_id(True)
    if api_key and voice_id:
        try:
            from elevenlabs.client import ElevenLabs  # noqa: F401
            _el_available = True
            print(f"[TTS] ElevenLabs 엔진 사용 (남성 {_el_voice_id(False)}"
                  f" / 여성 {_el_voice_id(True)})")
            return True
        except ImportError:
            print("[TTS] elevenlabs 패키지 미설치 → edge-tts 폴백")
    else:
        reason = "API_KEY" if not api_key else "VOICE_ID"
        print(f"[TTS] ELEVENLABS_{reason} 미설정 → edge-tts 폴백")
    _el_available = False
    return False


_NATIVE_COUNTERS = {
    "1": "한", "2": "두", "3": "세", "4": "네", "5": "다섯",
    "6": "여섯", "7": "일곱", "8": "여덟", "9": "아홉", "10": "열",
}
_NATIVE_UNITS = "개|명|번|장|대|곳|마리|잔|살|가지|차례|라운드"


def normalize_tts_numbers(text):
    """단위 앞 숫자를 자연스러운 고유어 수사로 읽게 한다.

    화면 자막과 원본 데이터는 숫자로 유지하고 TTS에 넘기는 문장만 바꾼다.
    예: 3개→세 개, 2명→두 명, 4라운드→네 라운드.
    """
    def repl(match):
        return f"{_NATIVE_COUNTERS[match.group(1)]} {match.group(2)}"
    pattern = rf"(?<![0-9])({'|'.join(_NATIVE_COUNTERS)})(?:\s*)({_NATIVE_UNITS})(?![가-힣])"
    return re.sub(pattern, repl, text)


async def generate_tts(texts, voice, out_dir, style=True, rate=DEFAULT_RATE,
                       preset=None, presets=None):
    """TTS 나레이션 mp3 생성. ElevenLabs 우선, 실패 시 edge-tts 폴백.

    presets를 주면 장면마다 다른 프리셋을 쓴다. 목소리가 바뀌면 음성과
    속도도 그 프리셋 값을 따라가야 해서 매 장면 다시 집어 온다.
    """
    use_el = _check_elevenlabs()

    results = []
    for i, text in enumerate(texts):
        text = normalize_tts_numbers(text)
        if not text.strip():
            results.append(None)
            continue
        # 장면별 프리셋이 있으면 음성·속도까지 그 설정으로 바꾼다.
        cur = (presets[i] if presets and i < len(presets) else None) or preset
        p = PRESETS.get(cur, {})
        cur_voice = p.get("voice", voice)
        cur_rate = p.get("rate", rate)

        raw_mp3 = os.path.join(out_dir, f"narr_raw_{i:02d}.mp3")
        mp3 = os.path.join(out_dir, f"narr_{i:02d}.mp3")

        el_ok = False
        if use_el:
            # ElevenLabs 원음의 음높이는 유지하고 재생 속도만 살짝 올린다.
            # 프리셋의 음성이 여성(SunHi)이면 여성 Voice ID, 아니면 남성.
            el_female = cur_voice in FEMALE_VOICES
            el_ok = _synth_elevenlabs(text, mp3, _el_voice_id(el_female))
            if el_ok:
                speed = float(os.environ.get("ELEVENLABS_SPEED", "1.08"))
                if abs(speed - 1.0) > 0.001:
                    fast_mp3 = os.path.join(out_dir, f"narr_fast_{i:02d}.mp3")
                    try:
                        subprocess.run(
                            ["ffmpeg", "-y", "-i", mp3, "-filter:a",
                             f"atempo={speed:.3f}", "-c:a", "libmp3lame",
                             "-q:a", "2", fast_mp3],
                            capture_output=True, check=True,
                        )
                        os.replace(fast_mp3, mp3)
                    except Exception as e:
                        print(f"  [경고] ElevenLabs 속도 조정 실패: {e}")
                g = "여" if el_female else "남"
                tag = f" [EL{g}]" if not cur else f" [EL{g}·{cur}]"
            else:
                print(f"  [폴백] ElevenLabs 실패 → edge-tts 시도")

        if not el_ok:
            # edge-tts 폴백
            import edge_tts
            comm = edge_tts.Communicate(text, cur_voice, rate=cur_rate)
            await comm.save(raw_mp3)
            # 성우 톤 후처리 (edge-tts만 — ElevenLabs는 이미 자연스러움)
            if style:
                try:
                    post_process_voice(raw_mp3, mp3, cur_voice, cur)
                except Exception as e:
                    print(f"  후처리 실패, 원본 사용: {e}")
                    os.replace(raw_mp3, mp3)
            else:
                os.replace(raw_mp3, mp3)
            tag = f" [{cur}]" if cur else ""

        # 길이 측정
        dur = get_duration(mp3)
        results.append({"path": mp3, "duration": dur})
        print(f"  TTS [{i+1}/{len(texts)}]{tag} {dur:.1f}초  {text[:28]}...")
    return results


def get_duration(media_path):
    """ffprobe로 미디어 길이(초) 반환."""
    r = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "csv=p=0", media_path],
        capture_output=True, text=True
    )
    return float(r.stdout.strip()) if r.stdout.strip() else DEFAULT_DURATION


def _pick_bgm():
    """assets/bgm/ 에서 mp3/wav 하나를 랜덤 선택. 없으면 None."""
    if not os.path.isdir(BGM_DIR):
        return None
    files = [f for f in os.listdir(BGM_DIR)
             if f.lower().endswith((".mp3", ".wav", ".m4a", ".ogg"))]
    return os.path.join(BGM_DIR, random.choice(files)) if files else None


def _mix_bgm(video_path, bgm_path, tmp_dir):
    """완성된 영상에 BGM을 낮은 볼륨으로 믹싱. 페이드인/아웃 포함."""
    total_dur = get_duration(video_path)
    fade_out_start = max(0, total_dur - 2.0)
    mixed = os.path.join(tmp_dir, "mixed_bgm.mp4")

    # BGM: 볼륨 낮추기 + 영상 길이에 맞춰 자르기 + 페이드인 1초 + 페이드아웃 2초
    af_bgm = (f"volume={BGM_VOLUME},"
              f"afade=t=in:st=0:d=1.0,"
              f"afade=t=out:st={fade_out_start:.2f}:d=2.0,"
              f"aresample=44100")

    cmd = [
        "ffmpeg", "-y",
        "-i", video_path,       # 0: 원본 영상 (TTS 오디오 포함)
        "-stream_loop", "-1",   # BGM 반복 재생
        "-i", bgm_path,         # 1: BGM
        "-filter_complex",
        f"[1:a]{af_bgm}[bgm];"
        f"[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy",         # 영상은 재인코딩 불필요
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart",
        "-shortest", mixed
    ]
    result = subprocess.run(cmd, capture_output=True)
    if result.returncode == 0:
        os.replace(mixed, video_path)
        print(f"  ♪ BGM 믹싱 완료: {os.path.basename(bgm_path)}")
        return True
    else:
        print(f"  ⚠ BGM 믹싱 실패 (영상은 그대로 유지): {result.stderr[:200]}")
        return False


def build_video(card_files, tts_results, output_path, tmp_dir, bgm=True):
    """카드 이미지 + TTS 오디오 → 세로 릴스 mp4."""
    segments = []

    for i, card in enumerate(card_files):
        # 각 장면의 표시 시간 결정
        if tts_results and i < len(tts_results) and tts_results[i]:
            dur = max(tts_results[i]["duration"] + 0.5, MIN_COVER_SEC)
            audio = tts_results[i]["path"]
        else:
            # 음성 없는 엔드카드는 장시간 무음으로 남지 않게 2초로 제한한다.
            # 본문 무음 장면은 기존 기본 길이를 유지한다.
            dur = 2.0 if i == len(card_files) - 1 else DEFAULT_DURATION
            audio = None

        seg_path = os.path.join(tmp_dir, f"seg_{i:02d}.mp4")

        # 4:5 카드를 9:16에 넣으면 위아래가 크게 빈다. 같은 이미지를 꽉 채워
        # 블러 처리한 뒤 배경으로 깔고, 그 위에 원본 카드를 얹는다.
        if i == 0:
            # ── 커버 훅: 줌인 모션 ──
            # 정적 이미지 대신 1.0→1.08x 줌인으로 첫 1초 시선 고정
            # scale을 시간에 따라 키운 뒤 crop으로 중앙 잘라내기
            zoom = 0.08
            vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{H},gblur=sigma=28,eq=brightness=-0.12[bg];"
                  f"[0:v]scale={W}:-1[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
                  f"scale=w='trunc(({W}*(1+t/{dur:.2f}*{zoom}))/2)*2'"
                  f":h='trunc(({H}*(1+t/{dur:.2f}*{zoom}))/2)*2'"
                  f":eval=frame,"
                  f"crop={W}:{H},format=yuv420p")
        else:
            # 본문 카드도 천천히 확대한다. 정지 화면처럼 보이지 않도록
            # 장면 끝까지 6% 움직이되, 자막이 잘리지 않도록 중앙에서 확대한다.
            zoom = 0.06
            vf = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=increase,"
                  f"crop={W}:{H},gblur=sigma=28,eq=brightness=-0.12[bg];"
                  f"[0:v]scale={W}:-1[fg];"
                  f"[bg][fg]overlay=(W-w)/2:(H-h)/2,"
                  f"scale=w='trunc(({W}*(1+t/{dur:.2f}*{zoom}))/2)*2'"
                  f":h='trunc(({H}*(1+t/{dur:.2f}*{zoom}))/2)*2'"
                  f":eval=frame,"
                  f"crop={W}:{H},format=yuv420p")

        # 이미지를 9:16(1080x1920)에 맞춤
        # 장면 전환 시 음성 끊김 방지: 오디오 끝에 짧은 페이드아웃 + 무음 패딩.
        # 모든 세그먼트 오디오를 44100Hz 스테레오로 통일해야 concat에서 안 끊긴다.
        if audio:
            # 오디오 필터: 끝 150ms 페이드아웃 → 44100Hz 스테레오 통일 → 끝에 0.3초 무음 패딩
            af = "afade=t=out:st={fade_st:.3f}:d=0.15,aresample=44100,apad=pad_dur=0.3".format(
                fade_st=max(0, tts_results[i]["duration"] - 0.15))
            cmd = ["ffmpeg", "-y", "-loop", "1", "-i", card,
                   "-i", audio, "-t", f"{dur:.2f}",
                   "-filter_complex", vf,
                   "-af", af, "-ac", "2",
                   "-r", "30",
                   "-c:a", "aac", "-b:a", "128k", "-shortest",
                   "-c:v", "libx264", "-profile:v", "high", "-level:v", "4.0",
                   "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "23", seg_path]
        else:
            cmd = ["ffmpeg", "-y", "-loop", "1", "-i", card,
                   "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                   "-t", f"{dur:.2f}",
                   "-filter_complex", vf, "-r", "30",
                   "-c:a", "aac", "-ac", "2", "-shortest",
                   "-c:v", "libx264", "-profile:v", "high", "-level:v", "4.0",
                   "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "23", seg_path]

        subprocess.run(cmd, capture_output=True, check=True)
        segments.append(seg_path)
        print(f"  세그먼트 [{i+1}/{len(card_files)}] {dur:.1f}초")

    # concat
    list_file = os.path.join(tmp_dir, "concat.txt")
    with open(list_file, "w") as f:
        for s in segments:
            f.write(f"file '{s}'\n")

    cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", list_file,
           "-c:v", "libx264", "-profile:v", "high", "-level:v", "4.0",
           "-pix_fmt", "yuv420p", "-preset", "fast", "-crf", "23",
           "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
           "-movflags", "+faststart",
           output_path]
    subprocess.run(cmd, capture_output=True, check=True)

    # 발행 전에 완성본에 재생 가능한 영상·음성 스트림이 있는지 확인한다.
    streams = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
         "-of", "csv=p=0", output_path],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    if "video" not in streams or (tts_results and "audio" not in streams):
        raise RuntimeError(f"완성 영상 스트림 누락: {streams}")

    # BGM 믹싱
    if bgm:
        bgm_file = _pick_bgm()
        if bgm_file:
            _mix_bgm(output_path, bgm_file, tmp_dir)
        else:
            print("  ♪ BGM 없음 — assets/bgm/ 에 mp3/wav 추가 시 자동 적용")

    total_dur = get_duration(output_path)
    size_mb = os.path.getsize(output_path) / 1024 / 1024
    print(f"\n  ✓ 릴스 완성: {output_path}")
    print(f"    길이: {total_dur:.1f}초  /  크기: {size_mb:.1f}MB")
    return output_path


def generate_thumbnail(script, card_dir, output_path):
    """릴스 커버 썸네일(9:16) 자동 생성 — CTR 최적화 v2.

    탐색탭 클릭률을 높이기 위한 설계 원칙:
    - 3~5단어 볼드 헤드라인 (작은 화면에서도 즉시 읽힘)
    - 숫자/금액은 노란색 강조 (재테크 니치 시선 끌기)
    - 핵심 콘텐츠는 중앙 1080×1080 안전영역 (그리드 크롭 대응)
    - 요소 최소화: 이모지·카테고리 뱃지 제거, 텍스트에 집중
    - 고대비 배경 (어두운 배경 + 밝은 텍스트)
    upload.py --batch 모드가 같은 이름 .jpg를 커버로 인식한다.
    """
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageFilter
        from cardnews import (font, FONT_BLACK, FONT_BOLD, FONT_MED,
                              THEMES, DEF_THEME, BRAND,
                              draw_glow_circles, wrap_char)
    except ImportError as e:
        print(f"  [알림] 썸네일 생성 스킵 — {e}")
        return None

    TW, TH = 1080, 1920  # 9:16

    # 피드 표지가 영상 0초 화면과 다르면 플랫폼 그리드에서 모든 릴스가
    # 같은 템플릿처럼 보인다. 별도 그래픽 표지를 만들지 말고 첫 번째 카드
    # (사진+제목)를 영상과 똑같이 9:16으로 합성해 커버로 사용한다.
    first_cards = card_images(card_dir)
    if first_cards:
        from PIL import ImageEnhance, ImageOps
        src = Image.open(first_cards[0]).convert("RGB")
        bg = ImageOps.fit(src, (TW, TH), method=Image.Resampling.LANCZOS)
        bg = bg.filter(ImageFilter.GaussianBlur(28))
        bg = ImageEnhance.Brightness(bg).enhance(0.72)

        fg = src.copy()
        fg.thumbnail((TW, TH), Image.Resampling.LANCZOS)
        canvas = bg.copy()
        canvas.paste(fg, ((TW - fg.width) // 2, (TH - fg.height) // 2))
        canvas.save(output_path, "JPEG", quality=94)
        print(f"  ✓ 첫 장면 사진 커버: {output_path}")
        return output_path

    cat = script.get("meta", {}).get("category", "")
    t = THEMES.get(cat, DEF_THEME)

    # ── 배경: 어두운 그래디언트 (텍스트 대비 확보) ──
    import numpy as np
    c1 = np.array(t["grad1"], dtype=np.float64) * 0.35
    c2 = np.array(t["grad2"], dtype=np.float64) * 0.25
    arr = np.zeros((TH, TW, 3), dtype=np.uint8)
    for y in range(TH):
        ratio = y / TH
        arr[y] = (c1 * (1 - ratio) + c2 * ratio).astype(np.uint8)
    img = Image.fromarray(arr)

    # 글로우 서클로 배경에 깊이감
    layer = Image.new("RGBA", (TW, TH), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    draw_glow_circles(ld, seed=42)
    base = img.convert("RGBA")
    base.alpha_composite(layer)
    img = base.convert("RGB")

    d = ImageDraw.Draw(img, "RGBA")

    # ── 그리드 안전영역 (중앙 1080×1080: y=420~1500) ──
    SAFE_TOP, SAFE_BOT = 420, 1500

    # ── 상단 브랜드 (안전영역 상단, 작게) ──
    if BRAND:
        bf = font(FONT_BOLD, 38)
        bb = d.textbbox((0, 0), BRAND, font=bf)
        bx = (TW - (bb[2] - bb[0])) // 2
        d.text((bx, SAFE_TOP + 30), BRAND, font=bf,
               fill=(255, 255, 255, 180),
               stroke_width=2, stroke_fill=(0, 0, 0, 100))

    # ── 메인 타이틀 (크고 굵게, 안전영역 중앙) ──
    cover = script.get("cover", {})
    lines = cover.get("lines", [script.get("title", "")])

    # <em> 태그에서 강조 텍스트 추출
    highlight_words = set()
    clean_lines = []
    for line in lines:
        for m in re.finditer(r"<em>(.*?)</em>", line):
            highlight_words.add(m.group(1).strip())
        clean = re.sub(r"</?[a-z]+>", "", line).strip()
        if clean:
            clean_lines.append(clean)

    # 숫자/금액 패턴도 자동 강조
    num_pattern = re.compile(r'\d[\d,]*\s*(?:억|만|천|조|원|%|배)')

    tf_big = font(FONT_BLACK, 100)
    max_w = TW - 160  # 좌우 80px 여백

    all_wrapped = []
    for cl in clean_lines:
        wrapped = wrap_char(d, cl, tf_big, max_w)
        all_wrapped.extend(wrapped)

    # 최대 4줄 (가독성)
    if len(all_wrapped) > 4:
        all_wrapped = all_wrapped[:4]

    # 중앙 배치
    line_h = 125
    total_text_h = len(all_wrapped) * line_h
    text_center_y = (SAFE_TOP + SAFE_BOT) // 2
    start_y = text_center_y - total_text_h // 2 + 30

    # 텍스트 뒤 반투명 패널 (텍스트 영역만 감싸기)
    pad_x, pad_y = 50, 40
    max_line_w = 0
    for wl in all_wrapped:
        bb = d.textbbox((0, 0), wl, font=tf_big)
        max_line_w = max(max_line_w, bb[2] - bb[0])
    panel_w = min(max_line_w + pad_x * 2, TW - 60)
    panel_h = total_text_h + pad_y * 2
    panel_x = (TW - panel_w) // 2
    panel_y = start_y - pad_y
    d.rounded_rectangle(
        [panel_x, panel_y, panel_x + panel_w, panel_y + panel_h],
        radius=32, fill=(0, 0, 0, 140)
    )

    # 텍스트 렌더링 (숫자/금액/강조 → 노란색, 나머지 → 흰색)
    accent = t.get("accent", (255, 230, 0))
    for i, wline in enumerate(all_wrapped):
        y = start_y + i * line_h
        bb = d.textbbox((0, 0), wline, font=tf_big)
        x = (TW - (bb[2] - bb[0])) // 2

        is_highlight = bool(num_pattern.search(wline))
        if not is_highlight:
            for hw in highlight_words:
                if hw in wline:
                    is_highlight = True
                    break

        fill = accent if is_highlight else (255, 255, 255)
        d.text((x + 3, y + 3), wline, font=tf_big, fill=(0, 0, 0, 200))
        d.text((x, y), wline, font=tf_big, fill=fill,
               stroke_width=1, stroke_fill=(0, 0, 0, 120))

    # ── 하단 워터마크 (안전영역 하단) ──
    if BRAND:
        wm_f = font(FONT_MED, 28)
        wm_text = f"@{BRAND}"
        bb = d.textbbox((0, 0), wm_text, font=wm_f)
        wx = (TW - (bb[2] - bb[0])) // 2
        d.text((wx, SAFE_BOT - 50), wm_text, font=wm_f,
               fill=(255, 255, 255, 120))

    # 저장
    img = img.convert("RGB")
    img.save(output_path, "JPEG", quality=92)
    print(f"  ✓ 커버 썸네일: {output_path}")
    return output_path


def main():
    ap = argparse.ArgumentParser(description="카드뉴스 → 릴스 영상 합성")
    ap.add_argument("script", nargs="?", help="대본 JSON")
    ap.add_argument("--cards", help="카드 이미지 디렉터리 (미지정 시 자동 추론)")
    ap.add_argument("--voice", default=None, help="TTS 음성 (프리셋보다 우선)")
    ap.add_argument("--rate", default=None,
                    help="발화 속도 (예: -10%%, +20%%). 프리셋보다 우선")
    ap.add_argument("--preset", default=None,
                    help="음성 프리셋. 쉼표로 여럿 주면 대본마다 하나를 "
                         "골라 쓴다 (예: 앵커,발랄녀). 가능: "
                         + ", ".join(PRESETS))
    ap.add_argument("--alternate", action="store_true",
                    help="--preset을 여럿 줬을 때 한 영상 안에서 장면마다 "
                         "번갈아 쓴다 (남녀 교대 진행 느낌)")
    ap.add_argument("--list-presets", action="store_true",
                    help="프리셋 목록만 출력하고 끝낸다")
    ap.add_argument("--no-tts", action="store_true", help="TTS 없이 무음 영상")
    ap.add_argument("--no-bgm", action="store_true",
                    help="배경음악(BGM) 없이 TTS만으로 영상 생성")
    ap.add_argument("--no-cover", action="store_true",
                    help="릴스 커버 썸네일(JPG) 생성 건너뜀")
    ap.add_argument("--no-style", action="store_true",
                    help="양상국 스타일 후처리 없이 원본 TTS 사용")
    ap.add_argument("--require-tts", action="store_true",
                    help="TTS가 실패하면 무음으로 넘어가지 않고 중단한다")
    ap.add_argument("-o", "--out", help="출력 mp4 경로")
    a = ap.parse_args()

    if a.list_presets:
        for k, v in PRESETS.items():
            print(f"  {k:6s} {v['voice']:34s} 피치 {v['pitch']:.2f}  "
                  f"속도 {v['rate']:>5s}  {v['desc']}")
        return

    if not a.script:
        ap.error("대본 JSON 경로가 필요합니다")

    pool = parse_preset_pool(a.preset)
    stem0 = os.path.splitext(os.path.basename(a.script))[0]
    chosen = pick_preset(pool, stem0)

    # 프리셋이 음성·속도를 정하고, 따로 준 값이 있으면 그쪽을 쓴다.
    prof = PRESETS.get(chosen, {})
    a.voice = a.voice or prof.get("voice", DEFAULT_VOICE)
    a.rate = a.rate or prof.get("rate", DEFAULT_RATE)

    script = load_script(a.script)
    stem = os.path.splitext(os.path.basename(a.script))[0]

    # 카드 디렉터리 추론
    if a.cards:
        card_dir = a.cards
    else:
        card_dir = os.path.join("out", "cards_" + stem.replace("news_", "", 1))

    cards = card_images(card_dir)
    print(f"대본: {a.script}")
    print(f"카드: {card_dir} ({len(cards)}장)")
    if pool and len(pool) > 1:
        mode = "장면마다 번갈아" if a.alternate else f"이 대본은 {chosen}"
        print(f"음성: 프리셋 {'/'.join(pool)} 중 {mode}")
    else:
        tag = f", 프리셋 {chosen}" if chosen else ""
        print(f"음성: {a.voice} (속도 {a.rate}{tag})")

    # 출력 경로
    out_dir = os.path.join("out", "reels")
    os.makedirs(out_dir, exist_ok=True)
    output = a.out or os.path.join(out_dir, f"{stem}.mp4")

    with tempfile.TemporaryDirectory() as tmp:
        # TTS 생성
        tts_results = None
        if not a.no_tts:
            print("\n1) TTS 생성")
            texts = narrations(script)
            per_scene = scene_presets(pool, stem, len(texts), a.alternate)
            try:
                tts_results = asyncio.run(generate_tts(texts, a.voice, tmp,
                                                       style=not a.no_style,
                                                       rate=a.rate,
                                                       preset=chosen,
                                                       presets=per_scene))
            except Exception as e:
                # 무음으로 조용히 넘어가면 음성 없는 영상이 완성본처럼 나온다.
                if a.require_tts:
                    raise SystemExit(f"[중단] TTS 실패: {e}")
                print(f"  [경고] TTS 실패: {e}")
                print("  → 무음 영상으로 전환")
                tts_results = None
            else:
                if a.require_tts and not any(tts_results or []):
                    raise SystemExit("[중단] TTS 결과가 비었습니다")

        # 영상 합성
        print(f"\n{'2' if not a.no_tts else '1'}) 영상 합성")
        build_video(cards, tts_results, output, tmp, bgm=not a.no_bgm)

    # 커버 썸네일 생성 (영상과 같은 이름 .jpg → upload.py --batch 자동 인식)
    if not a.no_cover:
        thumb_path = os.path.splitext(output)[0] + ".jpg"
        print(f"\n{'3' if not a.no_tts else '2'}) 커버 썸네일 생성")
        generate_thumbnail(script, card_dir, thumb_path)


if __name__ == "__main__":
    main()
