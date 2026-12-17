# -*- coding: utf-8 -*-
import argparse, glob, json, os, re, subprocess, sys, tempfile
from datetime import datetime, timedelta, timezone
from collections import Counter
ROOT=os.path.dirname(os.path.abspath(__file__))
SCRIPTS=os.path.join(ROOT,'out','scripts')
PUBLISHED=os.path.join(ROOT,'out','published.json')
ALLOWED_CATEGORIES={'재테크','저축·투자','보험·연금','세금·절약','돈습관','경제상식','인물화제'}
CATEGORY_ALIAS={'경제':'경제상식','경제·돈':'경제상식','물가':'경제상식','금융':'저축·투자','투자':'저축·투자','적금':'저축·투자','보험':'보험·연금','연금':'보험·연금','세금':'세금·절약','절약':'세금·절약','돈관리':'돈습관','월급':'돈습관','가계부':'돈습관','인물':'인물화제'}
# 인물화제(사람의 돈·직업 선택 이야기)는 허용하므로 '연예'·'아이돌'은 차단어에서 뺀다.
BLOCKED_KEYWORDS={'정치','국회','대통령','스포츠','축구','야구','부동산','아파트','분양','청약','전세','월세','주택','집값','증안펀드'}
TARGET_RATIO={c:20 for c in ALLOWED_CATEGORIES}
# 조회수 바닥이었던 반복 제목 틀(2026-12-17 성과분석). 이 문구가 든 제목은 게시하지 않는다.
BANNED_TITLE_PHRASES=('당신의 포트폴리오','포트폴리오는 안전','포트폴리오는 안녕','확인법')
# 증시 시황 소재는 한국시간 하루 1편만 게시한다.
MARKET_PATTERN=re.compile(r'증시|주가|코스피|코스닥|나스닥|폭락|급락|하락장|반등')
KST=timezone(timedelta(hours=9))

def normalize_category(cat): return CATEGORY_ALIAS.get((cat or '').strip(),(cat or '').strip())
def load_script(stem):
    try:
        with open(os.path.join(SCRIPTS,stem+'.json'),encoding='utf-8') as f: return json.load(f)
    except Exception: return {}
def meta(stem): return normalize_category(load_script(stem).get('meta',{}).get('category'))
def blocked(stem):
    d=load_script(stem)
    text=json.dumps(d,ensure_ascii=False)
    return any(k in text for k in BLOCKED_KEYWORDS)
def proofread_ok(stem):
    """실제 검수를 통과할 대본만 대기열에 남긴다."""
    source=os.path.join(SCRIPTS,stem+'.json')
    with tempfile.TemporaryDirectory() as td:
        candidate=os.path.join(td,stem+'.json')
        with open(source,'rb') as src, open(candidate,'wb') as dst: dst.write(src.read())
        result=subprocess.run([sys.executable,os.path.join(ROOT,'proofread.py'),candidate],
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        return result.returncode == 0
def records():
    try:
        with open(PUBLISHED,encoding='utf-8') as f: return json.load(f).get('items',[]) or []
    except Exception: return []
def done():
    out=set()
    for x in records():
        n=x.get('name') or x.get('script') or ''
        out.add(os.path.splitext(os.path.basename(str(n)))[0])
    return out
def duplicate_topic(stem):
    """같은 핵심 대상과 수치를 다시 포장한 대본은 재게시하지 않는다."""
    title=load_script(stem).get('title','')
    nums=set(re.findall(r'\d+(?:\.\d+)?',title))
    words=set(re.findall(r'[가-힣]{3,}',title))-{'당신의','이유','지금이','사람들'}
    if not nums or not words: return False
    for row in records()[-30:]:
        old=os.path.splitext(os.path.basename(str(row.get('name') or row.get('script') or '')))[0]
        old_title=load_script(old).get('title','')
        if (nums & set(re.findall(r'\d+(?:\.\d+)?',old_title))
                and words & (set(re.findall(r'[가-힣]{3,}',old_title))-{'당신의','이유','지금이','사람들'})):
            return True
    return False
def banned_title(stem):
    title=load_script(stem).get('title','')
    return any(p in title for p in BANNED_TITLE_PHRASES)
def is_market(stem):
    return bool(MARKET_PATTERN.search(load_script(stem).get('title','')))
def market_published_today(now=None):
    """오늘(KST) 이미 증시 시황 소재를 게시했는지."""
    today=(now or datetime.now(timezone.utc)).astimezone(KST).date()
    for row in records()[-10:]:
        try: ts=datetime.fromisoformat(str(row.get('published_at')).replace('Z','+00:00'))
        except Exception: continue
        if ts.tzinfo is None: ts=ts.replace(tzinfo=timezone.utc)
        if ts.astimezone(KST).date()!=today: continue
        name=os.path.splitext(os.path.basename(str(row.get('name') or row.get('script') or '')))[0]
        if is_market(name): return True
    return False
def queue():
    d=done(); out=[]; market_used=market_published_today()
    for p in sorted(glob.glob(os.path.join(SCRIPTS,'*.json')),reverse=True):
        s=os.path.splitext(os.path.basename(p))[0]
        if s in d or s.startswith(('test_','sample_')): continue
        if (meta(s) in ALLOWED_CATEGORIES and not blocked(s)
                and not banned_title(s) and not duplicate_topic(s) and proofread_ok(s)):
            if is_market(s):
                if market_used: continue
                market_used=True
            out.append(s)
    return out
def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--list',action='store_true'); a=ap.parse_args(); q=queue()
    if a.list:
        print(f'대기 {len(q)}건:')
        for s in q: print(f'  {s} [{meta(s)}]')
        return
    if not q: sys.stderr.write('대기열이 비었습니다 — 허용 주제 대본이 없습니다\n'); raise SystemExit(1)
    print(q[0])
if __name__=='__main__': main()
