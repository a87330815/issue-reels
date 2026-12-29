# -*- coding: utf-8 -*-
"""Final Korean copy gate for generated short-form scripts."""
import json, re, sys
from pathlib import Path
from urllib.parse import urlparse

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
    # 운영 기준: 표준어가 기본이며 검증된 '하지예' 계열만 대본 전체에서
    # 최대 한 번 허용한다. 다른 부산 어미나 분산 적용은 승인 대상이 아니다.
    if "카이" in joined: errors.append("금지 사투리 '~카이' 감지")
    if joined.count("하지예") > 1:
        errors.append("'하지예' 1회 초과")
    for ending in ("아닙니데이", "아입니까", "할게예", "겁니데이"):
        if ending in joined:
            errors.append(f"미승인 사투리: {ending}")
    banned_endings = re.compile(
        r"(카더라|카마|기라|재이|래이|라예|이라예|는교|아이가|아이라|는갑다|인갑다|"
        r"드릴게예|되지예|있지예|없지예|이지예)"
    )
    if banned_endings.search(joined): errors.append("허용되지 않은 사투리 감지")
    if "증안펀드" in joined:
        errors.append("소비자가 가입하는 상품처럼 오인시키는 증안펀드 콘텐츠 금지")
    # 수치·수익률·환율·지수 주장은 원문 URL까지 추적돼야 공개할 수 있다.
    # 매체명만 적힌 대본은 실제 기사와 숫자를 대조할 수 없으므로 발행을 막는다.
    meta = data.get("meta") or {}
    source_url = meta.get("source_url", "")
    if re.search(r"\d", joined) and not meta.get("source_url") and meta.get("source") not in ("자체 계산", "google_trends"):
        errors.append("수치 주장 원문 URL 없음")
    # 포인트데일리의 운세 페이지가 금융 기사로 오인돼 실제 릴스로 발행된
    # 재발 사례가 있었다. 금융 대본은 운세·점술 출처를 근거로 사용할 수 없다.
    source_host = urlparse(source_url).netloc.lower()
    finance_categories = {"재테크", "경제·돈", "보험·연금", "저축·투자"}
    if (meta.get("category") in finance_categories
            and source_host.endswith("pointdaily.co.kr")):
        errors.append("금융 대본에 검증 불가 운세 출처 사용")
    if (meta.get("category") in finance_categories
            and any(x in joined for x in ("근력", "운동이 필요", "건강 자산"))):
        errors.append("경제·돈 범위를 벗어난 건강 콘텐츠")
    if any(x in joined for x in ("월급의 10%를 먼저 떼어 같은 상품에 계속 넣기",)):
        errors.append("개인 상황을 무시한 단정형 금융 실행 지시")
    # 실제 발행물에서 발견된 산술·과장형 문구는 자동 교정하지 않고 차단한다.
    if "1500만원" in joined and "3750원" in joined:
        errors.append("적금 이자 계산 오류")
    risky_claims = (
        "다음 72% 수익은 당신 것", "당신의 20년 뒤 자산이 달라집니다",
        "포트폴리오 필수", "적금만으로는 인플레이션을 따라잡을 수 없습니다",
        # 2026-12-04 공개물에서 발견: 의료비 이용량 차이를 상품 우열이나
        # 가입 권유로 바꿔 말하면 보장 범위·자기부담 차이를 숨기게 된다.
        "보장 기술이 진화", "가입 시기가 늦을수록 더 좋",
        "4세대 상품을 선택할 기회", "4세대 상품을 선택하는 게",
        # 한 기업의 실적을 업종 전체로 확대하거나 서로 다른 시장 사건을
        # 인과처럼 연결한 문구는 원문 URL이 있어도 자동 게시하지 않는다.
        "보안 업체들은 아직 대부분 적자", "지난번 AI 버블이 꺼졌을 때",
        "사모펀드나 투자사 주가", "F&B 업종 전체의 실적 개선 타이밍",
        # 개인 재무상황을 확인하지 않은 자산배분·매수 지시도 차단한다.
        "미국 주식 비중을 조금씩 늘리", "투자 비중을 높일 준비",
        "적금에만 넣으면 절대 따라잡을 수 없는 수익",
        "돈이 있는 사람들이 주식으로 더 많이 번다는 뜻",
        "그들의 수익률은 적금의 3배 이상",
        "반도체 시장 약세를 인정", "ETF는 추가 하락 압박",
        "손절 기준", "다른 섹터로의 분산 기회",
        "손절매하고 다른 자산으로 재배치", "평균단가를 낮춰 추가 매수",
        # 과거 회계연도의 기준일을 현재 매수 마감으로 잘못 해석한 사례.
        "이미 배당을 받을 기한이 지났", "대부분 이미 11월 안에 기한이 끝났",
    )
    if any(x in joined for x in risky_claims):
        errors.append("수익 보장·단정형 금융 표현")
    if "의료비" in joined and "보험료" in joined and "차이" in joined:
        errors.append("의료비와 보험료를 같은 의미로 비교")
    if any(x in joined for x in ("엄청남", "진화했음")):
        errors.append("공개 자막에 부적절한 구어체·인과 단정")
    if re.search(r"[A-Za-z]{8,}", joined): errors.append("영문 혼입 문장 감지")
    if len(data.get("scenes", [])) != 4: errors.append("장면 수 4개 아님")
    if errors:
        print("검수 실패:", "; ".join(errors), file=sys.stderr); return 1
    data.setdefault("meta", {})["copy_proofread"] = True
    data["meta"]["proofread_notes"] = "오탈자·금칙 표현·사투리 어미·장면 수·수치 출처 자동 검수"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("검수 통과:", path)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
