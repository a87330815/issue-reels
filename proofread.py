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
    # 부산 말끝은 검증된 다섯 가지를 장면별로 자연스럽게 허용한다.
    # 없는 말을 만들거나 같은 어미를 과도하게 반복하면 게시를 차단한다.
    if "카이" in joined: errors.append("금지 사투리 '~카이' 감지")
    allowed_endings = ("하지예", "아닙니데이", "아입니까", "할게예", "겁니데이")
    for ending in allowed_endings:
        if joined.count(ending) > 2:
            errors.append(f"'{ending}' 반복 과다")
    banned_endings = re.compile(
        r"(카더라|카마|기라|재이|래이|라예|이라예|는교|아이가|아이라|는갑다|인갑다|"
        r"드릴게예|되지예|있지예|없지예|이지예)"
    )
    if banned_endings.search(joined): errors.append("허용되지 않은 사투리 감지")
    # 부산 말끝 콘셉트는 마지막 한마디가 아니라 대본 전체에 보여야 한다.
    scene_markers = 0
    for scene in data.get("scenes", []):
        narration = scene.get("narration", "")
        if any(x in narration for x in allowed_endings):
            scene_markers += 1
    if (data.get("meta") or {}).get("dialect_applied") and scene_markers < min(4, len(data.get("scenes", []))):
        errors.append(f"부산 말끝 분산 부족: {scene_markers}개 장면")
    if "증안펀드" in joined:
        errors.append("소비자가 가입하는 상품처럼 오인시키는 증안펀드 콘텐츠 금지")
    # 수치·수익률·환율·지수 주장은 원문 URL까지 추적돼야 공개할 수 있다.
    # 매체명만 적힌 대본은 실제 기사와 숫자를 대조할 수 없으므로 발행을 막는다.
    meta = data.get("meta") or {}
    if re.search(r"\d", joined) and not meta.get("source_url"):
        errors.append("수치 주장 원문 URL 없음")
    # 실제 발행물에서 발견된 산술·과장형 문구는 자동 교정하지 않고 차단한다.
    if "1500만원" in joined and "3750원" in joined:
        errors.append("적금 이자 계산 오류")
    risky_claims = (
        "다음 72% 수익은 당신 것", "당신의 20년 뒤 자산이 달라집니다",
        "포트폴리오 필수", "적금만으로는 인플레이션을 따라잡을 수 없습니다",
    )
    if any(x in joined for x in risky_claims):
        errors.append("수익 보장·단정형 금융 표현")
    if re.search(r"[A-Za-z]{8,}", joined): errors.append("영문 혼입 문장 감지")
    if len(data.get("scenes", [])) != 5: errors.append("장면 수 5개 아님")
    if errors:
        print("검수 실패:", "; ".join(errors), file=sys.stderr); return 1
    data.setdefault("meta", {})["copy_proofread"] = True
    data["meta"]["proofread_notes"] = "오탈자·금칙 표현·사투리 어미·장면 수·수치 출처 자동 검수"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("검수 통과:", path)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
