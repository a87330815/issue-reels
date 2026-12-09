#!/usr/bin/env python3
"""기록 JSON 두 쪽을 합친다. 같은 시간대에 다른 실행이 먼저 올린 기록을 지우지 않는다.

사용법: merge_json_records.py <우리쪽 파일> <대상 경로(원격 최신본)>

대상 경로에 원격본이 있으면 합친 결과를, 없으면 우리쪽을 그대로 쓴다.
구조를 못 알아보거나 JSON이 아니면 우리쪽으로 덮는다(기존 동작과 같다).
"""
import json
import shutil
import sys
from pathlib import Path

KEYS = ("media_id", "video_id", "id", "name", "card_dir", "video_url")


def key_of(item):
    if isinstance(item, dict):
        for k in KEYS:
            if item.get(k):
                return (k, str(item[k]))
        return ("_json", json.dumps(item, sort_keys=True, ensure_ascii=False))
    return ("_scalar", json.dumps(item, sort_keys=True, ensure_ascii=False))


def union(theirs, ours):
    """원격본 뒤에 우리쪽의 새 항목만 붙인다. 순서는 원격본을 따른다."""
    out, seen = [], set()
    for src in (theirs, ours):
        for item in src:
            k = key_of(item)
            if k in seen:
                continue
            seen.add(k)
            out.append(item)
    return out


def count(value):
    if isinstance(value, dict):
        value = value.get("items", value)
    try:
        return len(value)
    except TypeError:
        return 0


def merge(theirs, ours):
    if isinstance(ours, list) and isinstance(theirs, list):
        return union(theirs, ours)
    if isinstance(ours, dict) and isinstance(theirs, dict):
        if isinstance(ours.get("items"), list) and isinstance(theirs.get("items"), list):
            merged = dict(theirs)
            merged.update({k: v for k, v in ours.items() if k != "items"})
            merged["items"] = union(theirs["items"], ours["items"])
            return merged
        merged = dict(theirs)
        merged.update(ours)
        return merged
    return None


def main():
    if len(sys.argv) != 3:
        print("사용법: merge_json_records.py <우리쪽 파일> <대상 경로>", file=sys.stderr)
        return 2
    ours_path, dest = Path(sys.argv[1]), Path(sys.argv[2])
    if not ours_path.is_file():
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.suffix != ".json" or not dest.is_file():
        shutil.copyfile(ours_path, dest)
        return 0
    try:
        ours = json.loads(ours_path.read_text(encoding="utf-8"))
        theirs = json.loads(dest.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        print("  합치지 못해 우리쪽으로 덮습니다 (%s): %s" % (dest, e))
        shutil.copyfile(ours_path, dest)
        return 0
    merged = merge(theirs, ours)
    if merged is None:
        shutil.copyfile(ours_path, dest)
        return 0
    dest.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("  합침: %s (원격 %s건 → %s건)" % (dest, count(theirs), count(merged)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
