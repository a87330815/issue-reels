"""Generate TTS MP3 files from library.json scripts using ElevenLabs API.

Reads ELEVENLABS_KEY, ELEVENLABS_VOICE_FEMALE, ELEVENLABS_VOICE_MALE from env.
Outputs per-card audio: docs/vlog/tts/{topic_id}_{voice}_{cardIndex}.mp3
and docs/vlog/tts/index.json with metadata.
"""

import json, os, re, sys, time, hashlib, urllib.request, urllib.error

LIBRARY = os.path.join(os.path.dirname(__file__), "..", "docs", "vlog", "library.json")
OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "docs", "vlog", "tts")
MODEL = "eleven_multilingual_v2"
VOICE_SETTINGS = {"stability": 0.5, "similarity_boost": 0.75, "speed": 1.15}


def generate(text: str, voice_id: str, api_key: str) -> bytes:
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format=mp3_44100_128"
    payload = json.dumps({"text": text, "model_id": MODEL, "voice_settings": VOICE_SETTINGS}).encode()
    req = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "xi-api-key": api_key,
    })
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(10 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError:
            if attempt < 2:
                time.sleep(5)
                continue
            raise


def split_script(script: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n", script.strip()) if p.strip()]


def main():
    api_key = os.environ.get("ELEVENLABS_KEY", "")
    voices = {
        "female": os.environ.get("ELEVENLABS_VOICE_FEMALE", ""),
        "male": os.environ.get("ELEVENLABS_VOICE_MALE", ""),
    }

    if not api_key:
        print("ELEVENLABS_KEY not set, skipping.")
        sys.exit(0)

    active_voices = {k: v for k, v in voices.items() if v}
    if not active_voices:
        print("No voice IDs set, skipping.")
        sys.exit(0)

    with open(LIBRARY, encoding="utf-8") as f:
        lib = json.load(f)

    os.makedirs(OUT_DIR, exist_ok=True)

    idx_path = os.path.join(OUT_DIR, "index.json")
    try:
        with open(idx_path, encoding="utf-8") as f:
            idx = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        idx = {}

    generated = 0
    skipped = 0

    for topic in lib.get("topics", []):
        tid = topic["id"]
        script = topic.get("script", "")
        if not script:
            continue
        cards = topic.get("cards", [])
        paragraphs = split_script(script)
        n_cards = len(cards)
        # If paragraphs don't match card count, generate as single file
        if len(paragraphs) != n_cards:
            paragraphs = [script]
            n_cards = 1

        for vname, vid in active_voices.items():
            for ci, para in enumerate(paragraphs):
                para_hash = hashlib.sha256(para.encode()).hexdigest()[:12]
                entry_key = f"{tid}_{vname}_{ci}"
                fname = f"{tid}_{vname}_{ci}.mp3"
                fpath = os.path.join(OUT_DIR, fname)

                if idx.get(entry_key, {}).get("hash") == para_hash and os.path.exists(fpath):
                    skipped += 1
                    continue

                print(f"Generating {fname}...")
                try:
                    data = generate(para, vid, api_key)
                    with open(fpath, "wb") as out:
                        out.write(data)
                    idx[entry_key] = {
                        "file": fname, "hash": para_hash,
                        "topic": tid, "voice": vname, "card": ci,
                    }
                    generated += 1
                    time.sleep(1)
                except Exception as e:
                    print(f"  ERROR: {e}")

            # Store topic-level metadata
            idx[f"{tid}_{vname}"] = {
                "topic": tid, "voice": vname, "cards": n_cards,
                "hash": hashlib.sha256(script.encode()).hexdigest()[:12],
            }

    with open(idx_path, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)

    print(f"Done. Generated {generated}, skipped {skipped} (unchanged).")


if __name__ == "__main__":
    main()
