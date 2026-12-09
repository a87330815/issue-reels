#!/usr/bin/env bash
# 현재 브랜치에 기록을 올린다. 같은 시간대에 다른 워크플로가 먼저 올렸으면
# 리베이스로 충돌을 내지 않고, 원격 최신본 위에 우리 변경만 다시 얹는다.
#
# 사용법: ci/push_main.sh "<커밋 메시지>" <파일 또는 폴더...>
#
# 왜 리베이스를 쓰지 않는가: out/published*.json 같은 기록 파일은 실행마다
# 같은 줄이 바뀌어서 리베이스가 매번 충돌했다(2026-12-08 발행 실패 원인).
# -X ours 로 덮으면 먼저 올라간 기록이 지워진다. 그래서 JSON은 항목 단위로
# 합치고(ci/merge_json_records.py), 로그 같은 그 외 파일은 우리쪽으로 덮는다.
#
# 올릴 브랜치는 실행 중인 브랜치다(GITHUB_REF_NAME). 예약 실행은 main,
# 기능 브랜치 push 는 그 브랜치. 바꾸려면 PUSH_BRANCH 로 지정한다.
set -euo pipefail

MSG="${1:?커밋 메시지가 필요합니다}"
shift

if [ "${GITHUB_EVENT_NAME:-}" = "pull_request" ] || [[ "${GITHUB_REF_NAME:-}" == */merge ]]; then
  echo "::warning::풀 리퀘스트 실행에서는 기록을 올리지 않습니다"
  exit 0
fi

BRANCH="${PUSH_BRANCH:-${GITHUB_REF_NAME:-}}"
if [ -z "$BRANCH" ] || [ "$BRANCH" = "HEAD" ]; then
  BRANCH="$(git rev-parse --abbrev-ref HEAD)"
  [ "$BRANCH" = "HEAD" ] && BRANCH=main
fi

# 원격 최신본으로 되돌리면 저장소에 있는 이 스크립트와 합치기 도구도 사라진다.
# 되돌리기 전에 밖으로 복사해 두고 그 사본을 쓴다.
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
MERGE="$WORK/merge_json_records.py"
if ! cp "$(git rev-parse --show-toplevel)/ci/merge_json_records.py" "$MERGE" 2>/dev/null; then
  echo "::warning::ci/merge_json_records.py 가 없어 합치기 없이 우리쪽으로 덮습니다"
  MERGE=""
fi

git config user.name "github-actions[bot]"
git config user.email "github-actions[bot]@users.noreply.github.com"

for p in "$@"; do
  [ -e "$p" ] && git add -Af "$p" || true
done

if git diff --cached --quiet; then
  echo "커밋할 변경 없음"
  exit 0
fi

# 우리가 바꾼 파일의 현재 내용을 보관한다. 원격본으로 되돌린 뒤 다시 얹는다.
KEEP="$WORK/keep"
mapfile -t PATHS < <(git diff --cached --name-only)
for p in "${PATHS[@]}"; do
  if [ -f "$p" ]; then
    mkdir -p "$KEEP/$(dirname "$p")"
    cp -p "$p" "$KEEP/$p"
  fi
done

git commit -q -m "$MSG"

for i in 1 2 3 4 5; do
  if git push -q origin "HEAD:refs/heads/$BRANCH"; then
    echo "푸시 완료: $BRANCH (시도 $i, 파일 ${#PATHS[@]}개)"
    exit 0
  fi
  echo "원격이 앞서 있습니다. $BRANCH 최신본 위에 다시 얹습니다 (시도 $i)"
  git fetch -q origin "$BRANCH"
  git reset -q --hard FETCH_HEAD
  for p in "${PATHS[@]}"; do
    [ -f "$KEEP/$p" ] || continue
    if [ -n "$MERGE" ]; then
      python3 -I "$MERGE" "$KEEP/$p" "$p"
    else
      mkdir -p "$(dirname "$p")" && cp -p "$KEEP/$p" "$p"
    fi
  done
  for p in "${PATHS[@]}"; do
    [ -e "$p" ] && git add -Af "$p" || true
  done
  if git diff --cached --quiet; then
    echo "원격본과 같아져 올릴 것이 없습니다"
    exit 0
  fi
  git commit -q -m "$MSG"
  sleep $((i * 3))
done

echo "::error::기록 푸시 실패 (5회 시도). 원격 $BRANCH 를 확인해 주세요."
exit 1
