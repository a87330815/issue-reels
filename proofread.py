# -*- coding: utf-8 -*-
"""Final Korean copy gate for generated short-form scripts."""
import json, re, sys
from pathlib import Path

REPLACEMENTS = {
    "안자가 사인": "안전 자산",
    "안자가산": "안전 자산",
    "사인": "사인",  # do not rewrite ordinary words
    "됬": "됐",
    "않되": "안 돼",
    "할수": "할 수",
    "할수있": "할 수 있",
    "되요": "돼요",
    "됬습니다": "됐습니다",
    "있읍니다": "있습니다",
}
# These are not acceptable in a public caption unless explicitly intended.
SUSPICIOUS = (
    "�", "안자가 사인", "됬", "않되", "되요", "됬습니다",
    # 실제 발행물에서 확인된 가짜 사투리 — 한 건이라도 남으면 게시 차단
    "정도카이", "하나카더라", "짜둬있었기에라는기라",
    "나이카마", "목표카마", "버텨내재이",
    "단순하다카이", "여름들도", "아이 않을까", "세가지라카이",
)
# Common 부산 endings allowed after dialect pass; the gate rejects accidental
# malformed endings while allowing ordinary standard Korean narration.
BAD_ENDINGS = re.compile(r"(습니더|합니더|했니더|입니더)$")

def text_parts(data):
    out = [data.get("title","")]
    out += (data.get("cover") or {}).get("lines", [])
    out += [(s.get("narration") or "") + " " + (s.get("subtitle") or "") for s in data.get("scenes", [])]
    return out

def main():
    if len(sys.argv) != 2:
        print("usage: proofread.py SCRIPT.json", file=sys.stderr); return 2
    path = Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for key in ("title", "cover", "scenes"):
        pass
    def fix(value):
        nonlocal changed
        for old, new in REPLACEMENTS.items():
            if old in value and old != new:
                value = value.replace(old, new); changed = True
        return value
    data["title"] = fix(data.get("title",""))
    cover = data.get("cover") or {}
    cover["lines"] = [fix(x) for x in cover.get("lines", [])]
    data["cover"] = cover
    for scene in data.get("scenes", []):
        scene["narration"] = fix(scene.get("narration",""))
        scene["subtitle"] = fix(scene.get("subtitle",""))
    parts = text_parts(data)
    joined = " ".join(parts)
    errors = []
    for token in SUSPICIOUS:
        if token in joined: errors.append(f"suspicious token: {token}")
    if BAD_ENDINGS.search(joined): errors.append("북부/경북식 사투리 어미 감지")
    # 부산 말끝은 대본 전체에 분산한다. '~카이'와 검증되지 않은 표현은 금지하고,
    # 지점장님이 확정한 말끝과 그 직접 활용형만 허용한다.
    if "카이" in joined: errors.append("금지 사투리 '~카이' 감지")
    allowed_markers = (
        "하지예", "아닙니데이", "아입니까", "할게예", "드릴게예", "겁니데이",
        "되지예", "있지예", "없지예", "이지예", "지예",
    )
    dialect_count = sum(joined.count(x) for x in allowed_markers)
    dialect_scenes = sum(
        1 for scene in data.get("scenes", [])
        if any(x in (scene.get("narration") or "") for x in allowed_markers)
    )
    if dialect_count < 3 or dialect_scenes < 3:
        errors.append("부산 말끝 부족: 최소 3개 장면에 적용 필요")
    banned_endings = re.compile(
        r"(카더라|카마|기라|재이|래이|라예|이라예|는교|아이가|아이라|는갑다|인갑다)"
    )
    if banned_endings.search(joined): errors.append("허용되지 않은 사투리 감지")
    if re.search(r"[A-Za-z]{8,}", joined): errors.append("영문 혼입 문장 감지")
    if len(data.get("scenes", [])) != 5: errors.append("장면 수 5개 아님")
    if errors:
        print("검수 실패:", "; ".join(errors), file=sys.stderr); return 1
    data.setdefault("meta", {})["copy_proofread"] = True
    data["meta"]["proofread_notes"] = "오탈자·금칙 표현·사투리 어미·장면 수 자동 검수"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("검수 통과:", path)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
