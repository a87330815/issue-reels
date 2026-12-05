# -*- coding: utf-8 -*-
import argparse, glob, json, os, re, subprocess, sys, tempfile
from collections import Counter
ROOT=os.path.dirname(os.path.abspath(__file__))
SCRIPTS=os.path.join(ROOT,'out','scripts')
PUBLISHED=os.path.join(ROOT,'out','published.json')
ALLOWED_CATEGORIES={'재테크','저축·투자','보험·연금','세금·절약','돈습관','경제상식'}
CATEGORY_ALIAS={'경제':'경제상식','경제·돈':'경제상식','물가':'경제상식','금융':'저축·투자','투자':'저축·투자','적금':'저축·투자','보험':'보험·연금','연금':'보험·연금','세금':'세금·절약','절약':'세금·절약','돈관리':'돈습관','월급':'돈습관','가계부':'돈습관'}
BLOCKED_KEYWORDS={'연예','아이돌','정치','국회','대통령','스포츠','축구','야구','부동산','아파트','분양','청약','전세','월세','주택','집값','증안펀드'}
TARGET_RATIO={c:20 for c in ALLOWED_CATEGORIES}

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
def queue():
    d=done(); out=[]
    for p in sorted(glob.glob(os.path.join(SCRIPTS,'*.json')),reverse=True):
        s=os.path.splitext(os.path.basename(p))[0]
        if s in d or s.startswith(('test_','sample_')): continue
        if (meta(s) in ALLOWED_CATEGORIES and not blocked(s)
                and not duplicate_topic(s) and proofread_ok(s)): out.append(s)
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
