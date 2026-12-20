#!/usr/bin/env python3
"""사이다썰 — 새 사이다 사연·참교육 영상을 모아 data/videos.json 에 넣는다.

  python3 tools/collect.py                  # 후보를 모아 검증하고 data/pending.json 에 쌓는다
  python3 tools/collect.py --limit 15       # 이번에 볼 후보 수(기본 20)
  python3 tools/collect.py --apply FILE     # 임베드 재생 검증까지 통과한 ID 목록을 반영한다
  python3 tools/collect.py --report         # 지금 목록 상태만 본다

검증 규칙(앱 패밀리 공통):
  ① oEmbed 200  — https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v=<ID>
  ② 실제 임베드 재생 — 이 샌드박스는 유튜브가 익명 재생을 봇으로 막으므로 여기서는 확인할 수 없다.
     저장소 gh-pages 에 올린 검증 페이지(ytverify.html)를 원격 Chrome 으로 열어 상태 1/3 을 확인하고,
     통과한 ID 만 --apply 로 넣는다. ID 를 지어내지 않는다.
  ③ 퍼가기 금지(오류 101/150)·재생 불가·19금·잔혹 고어·예고편·쇼츠는 넣지 않는다.
  ④ 설명은 공개 시청 페이지의 원문 설명(attributedDescription)에서 홍보·링크·타임스탬프를 걷어낸 앞 140자만.
     원문이 홍보뿐이면 비워 둔다.
"""
import argparse
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "videos.json")
PENDING = os.path.join(ROOT, "data", "pending.json")

CATS = ["직장·갑질 참교육", "진상 역관광", "시댁·가족 사이다", "인생 역전·복수"]

# 분류별 검색어 — 새 영상이 계속 나오는 말로 둔다
QUERIES = {
    "직장·갑질 참교육": ["직장 상사 갑질 사이다", "갑질 참교육 사연", "회식 갑질 사연", "인성 참교육 사연", "부장님 참교육", "직장 썰 사이다", "회사 갑질 사이다", "신입사원 참교육"],
    "진상 역관광": ["진상 손님 사이다", "카페 진상 사이다", "식당 진상 역관광", "알바생 사이다 사연", "이웃 진상 사이다", "진상 역관광 사연", "편의점 진상 사연", "민원인 참교육"],
    "시댁·가족 사이다": ["시댁 사이다 사연", "명절 시댁 사이다", "친척 사이다 썰", "상속 사이다 사연", "시누이 사이다", "시어머니 사이다 사연", "가족 역관광 사연", "시댁 참교육"],
    "인생 역전·복수": ["인생 역전 실화 사연", "복수 사이다 썰", "무시당한 사람 반전", "인생 역전 사연", "무시한 사람 참교육", "사연 라디오 역전", "통쾌한 복수 사연", "인생역전 낭독"],
}

KEEP = ("사이다", "참교육", "역관광", "갑질", "진상", "시댁", "시어머니", "시누이", "친척", "상속", "명절", "복수", "역전", "반전", "직장", "상사", "알바", "카페", "이웃", "회식", "툰", "썰", "사연")
BAD = ("잔혹", "고어", "엽기", "19금", "성인", "야한", "섹스", "노출", "자살", "극단적 선택", "마약", "불륜", "바람", "외도", "이혼", "실명", "법정",
       "예능", "예고", "티저", "리액션", "인터뷰", "뉴스", "기사", "시상식", "쇼츠", "shorts", "Shorts",
       "다시보기", "풀버전", "무료영화", "메이킹", "비하인드", "OST", "뮤직비디오", "MV", "강의", "수업", "튜토리얼", "브이로그", "vlog", "ASMR")
DESC_STOP = re.compile(r"(구독|좋아요|알림|링크|http|www\.|#\S+|@\S+|\d{1,2}:\d{2})")


def curl(url, data=None, timeout=30):
    cmd = ["curl", "-s", "-m", str(timeout), "-A", UA, "-H", "Accept-Language: ko-KR,ko;q=0.9"]
    if data is not None:
        cmd += ["-H", "Content-Type: application/json", "-X", "POST", "--data-binary", "@-"]
    cmd.append(url)
    r = subprocess.run(cmd, input=data, capture_output=True, text=True)
    return r.stdout


def initial_json(html):
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
    if not m:
        m = re.search(r'ytInitialData"\]\s*=\s*(\{.*?\});', html, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


def walk(node, key):
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if key in cur:
                yield cur[key]
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append(v)


def text_of(obj):
    if not isinstance(obj, dict):
        return ""
    if "simpleText" in obj:
        return obj["simpleText"]
    if "runs" in obj:
        return "".join(r.get("text", "") for r in obj["runs"])
    return ""


def secs(t):
    if not t:
        return 0
    p = [int(x) for x in re.findall(r"\d+", t)]
    if len(p) == 3:
        return p[0] * 3600 + p[1] * 60 + p[2]
    if len(p) == 2:
        return p[0] * 60 + p[1]
    return 0


def search(q):
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q) + "&hl=ko&gl=KR"
    data = initial_json(curl(url))
    out = []
    if not data:
        return out
    for vr in walk(data, "videoRenderer"):
        vid = vr.get("videoId")
        if not vid:
            continue
        out.append(dict(id=vid, title=text_of(vr.get("title", {})),
                        channel=text_of(vr.get("ownerText", {})) or text_of(vr.get("longBylineText", {})),
                        lengthText=text_of(vr.get("lengthText", {})),
                        views=text_of(vr.get("viewCountText", {}))))
    return out


def oembed(vid):
    url = ("https://www.youtube.com/oembed?url="
           + urllib.parse.quote("https://www.youtube.com/watch?v=" + vid) + "&format=json")
    body = curl(url, timeout=20)
    try:
        d = json.loads(body)
    except Exception:
        return None
    if not d.get("title"):
        return None
    return d


def description(vid):
    html = curl(f"https://www.youtube.com/watch?v={vid}&hl=ko&gl=KR")
    m = re.findall(r'"attributedDescription":\{"content":"((?:[^"\\]|\\.)*)"', html)
    if not m:
        return ""
    try:
        d = json.loads('"' + m[0] + '"')
    except Exception:
        d = m[0]
    keep = []
    for line in d.splitlines():
        line = line.strip()
        if not line:
            if keep:
                break
            continue
        if DESC_STOP.search(line):
            continue
        keep.append(line)
        if len(" ".join(keep)) >= 140:
            break
    clean = re.sub(r"\s+", " ", " ".join(keep)).strip()
    clean = re.sub(r"[▶■◆★☆♥♡]+", " ", clean).strip()
    return clean[:140]


def thumb(vid):
    """썸네일을 thumbs/<id>.webp 로 저장하고 종횡비를 돌려준다."""
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    import thumbs  # noqa: E402  (같은 폴더의 썸네일 도구)
    path, ar = thumbs.make(vid)
    return ar


def load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def save(rows):
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)


def collect(limit):
    rows = load()
    known = {r["id"] for r in rows}
    pend = []
    if os.path.exists(PENDING):
        with open(PENDING, encoding="utf-8") as f:
            pend = json.load(f)
    pend_ids = {r["id"] for r in pend}
    picked = 0
    for tag in CATS:
        for q in QUERIES[tag]:
            for c in search(q):
                vid = c["id"]
                if vid in known or vid in pend_ids:
                    continue
                t = (c["title"] or "").lower()
                if not any(k in t for k in KEEP):
                    continue
                if any(b in t for b in BAD):
                    continue
                L = secs(c["lengthText"])
                if L < 180 or L > 5400:
                    continue
                oe = oembed(vid)
                if not oe:
                    print("oEmbed 실패 — 건너뜀", vid, file=sys.stderr)
                    continue
                try:
                    ar = thumb(vid)
                except Exception as e:
                    print("썸네일 실패 — 건너뜀", vid, e, file=sys.stderr)
                    continue
                rec = dict(id=vid, title=re.sub(r"\s+", " ", oe.get("title") or c["title"]).strip(),
                           channel=oe.get("author_name") or c["channel"], tag=tag, ar=ar, len=L,
                           desc=description(vid), views=c.get("views", ""))
                pend.append(rec)
                pend_ids.add(vid)
                picked += 1
                print(f"+ [{tag}] {vid} {rec['len']}s | {rec['title'][:60]}")
                if picked >= limit:
                    break
            if picked >= limit:
                break
        if picked >= limit:
            break
    os.makedirs(os.path.dirname(PENDING), exist_ok=True)
    with open(PENDING, "w", encoding="utf-8") as f:
        json.dump(pend, f, ensure_ascii=False, indent=1)
    print(f"\n후보 {len(pend)}편을 {PENDING} 에 모았습니다.", file=sys.stderr)
    ids = [r["id"] for r in pend if r["id"] not in known]
    print("임베드 재생 검증용 ID:", ",".join(ids), file=sys.stderr)


def apply(path):
    rows = load()
    with open(PENDING, encoding="utf-8") as f:
        pend = {r["id"]: r for r in json.load(f)}
    ok = []
    with open(path, encoding="utf-8") as f:
        raw = f.read()
    # "ID" 또는 "ID<TAB>tag" 한 줄씩, 또는 검증 페이지 결과("ID ok") 모두 받는다
    for line in raw.replace(",", "\n").splitlines():
        parts = [x for x in re.split(r"[\t ]+", line.strip()) if x]
        if not parts:
            continue
        vid = parts[0]
        if vid not in pend:
            continue
        if len(parts) > 1 and parts[1] not in ("ok",) and parts[1] in CATS:
            pend[vid]["tag"] = parts[1]
        ok.append(pend[vid])
    if not ok:
        print("반영할 ID 가 없습니다.", file=sys.stderr)
        return
    rows = ok + [r for r in rows if r["id"] not in {x["id"] for x in ok}]
    save(rows)
    left = [r for r in pend.values() if r["id"] not in {x["id"] for x in ok}]
    with open(PENDING, "w", encoding="utf-8") as f:
        json.dump(left, f, ensure_ascii=False, indent=1)
    print(f"{len(ok)}편을 목록 맨 앞에 넣었습니다. 모두 {len(rows)}편.")


def report():
    rows = load()
    from collections import Counter
    print(f"{len(rows)}편 —", dict(Counter(r["tag"] for r in rows)))
    print("설명 있음", sum(1 for r in rows if r.get("desc")), "편")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20)
    ap.add_argument("--apply", metavar="FILE")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    if a.report:
        report()
    elif a.apply:
        apply(a.apply)
    else:
        collect(a.limit)
