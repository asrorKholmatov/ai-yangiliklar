#!/usr/bin/env python3
"""AI/ML yangiliklar agenti.

Har ishga tushganda:
  1. 20 ga yaqin manbadan (laboratoriya bloglari, Hacker News, Reddit,
     Hugging Face kunlik maqolalari, texnologiya nashrlari) yangiliklarni yig'adi.
  2. Har biriga ball qo'yadi: manba ishonchliligi + mashhurlik + kalit so'zlar
     + nechta manbada chiqqani.
  3. SQLite bazaga saqlaydi (takrorlarni birlashtiradi).
  4. index.html sahifasi va Markdown hisobotlarini yaratadi:
     kunlik top 10, haftalik top 10, so'nggi 24 soatdagi barcha yangiliklar.
  5. Top 10 ga yangi kirgan yangiliklar haqida macOS bildirishnomasini yuboradi.

Faqat Python standart kutubxonasi ishlatiladi, API kalit kerak emas.

Ishlatish:
  python3 agent.py            # yig'ish + sahifa yaratish
  python3 agent.py --open     # keyin sahifani brauzerda ochish
  python3 agent.py --quiet    # bildirishnomasiz
"""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

# ---------------------------------------------------------------- sozlamalar

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("AI_NEWS_DIR", HERE)).expanduser()
DB_PATH = DATA_DIR / "news.db"
HTML_PATH = DATA_DIR / "index.html"
REPORTS_DIR = Path(os.environ.get("AI_NEWS_REPORTS", DATA_DIR / "hisobotlar")).expanduser()
REPO_URL = os.environ.get("AI_NEWS_REPO", "")  # saytdagi arxiv havolasi uchun (ixtiyoriy)

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X) ai-news-digest/1.0"
DAY = 24 * 3600
WEEK = 7 * DAY
TOP_N = 10
MAX_PER_SOURCE = 3  # top 10 ichida bitta manbadan ko'pi bilan nechta

# (nom, url, ishonchlilik og'irligi, faqat AI mavzusini filtrlash kerakmi)
RSS_SOURCES = [
    ("OpenAI", "https://openai.com/news/rss.xml", 4.0, False),
    ("Google DeepMind", "https://deepmind.google/blog/rss.xml", 4.0, False),
    ("Google AI", "https://blog.google/technology/ai/rss/", 3.0, False),
    ("Google Research", "https://research.google/blog/rss/", 3.0, False),
    ("Hugging Face", "https://huggingface.co/blog/feed.xml", 3.0, False),
    ("Microsoft Research", "https://www.microsoft.com/en-us/research/feed/", 2.5, True),
    ("NVIDIA Developer", "https://developer.nvidia.com/blog/feed", 1.8, True),
    ("BAIR (Berkeley)", "https://bair.berkeley.edu/blog/feed.xml", 2.5, False),
    ("MIT Tech Review", "https://www.technologyreview.com/topic/artificial-intelligence/feed", 2.2, False),
    ("The Verge", "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml", 1.6, False),
    ("TechCrunch", "https://techcrunch.com/category/artificial-intelligence/feed/", 1.6, False),
    ("VentureBeat", "https://venturebeat.com/category/ai/feed/", 1.3, False),
    ("Simon Willison", "https://simonwillison.net/atom/everything/", 2.3, True),
    ("Import AI", "https://importai.substack.com/feed", 2.3, False),
    ("Latent Space", "https://www.latent.space/feed", 2.2, False),
    ("Interconnects", "https://www.interconnects.ai/feed", 2.2, False),
]
# Reddit avtomatik so'rovlarni bloklaydi (403), shuning uchun bo'sh. Kerak bo'lsa qo'shing.
REDDIT_SUBS: list[tuple[str, float]] = []
HN_WEIGHT = 1.0
HF_PAPERS_WEIGHT = 1.2

# Umumiy manbalarda (HN, aralash bloglar) faqat shu so'zlar bo'lsa olinadi
AI_RE = re.compile(
    r"\b(ai|a\.i\.|agi|llms?|gpt[-\w.]*|o\d|chatgpt|machine[- ]learning|deep[- ]learning|neural|"
    r"transformers?|diffusion|openai|anthropic|claude|gemini|gemma|deepmind|llama|mistral|qwen|"
    r"deepseek|grok|hugging ?face|chatbots?|reinforcement learning|rlhf|fine-?tun\w*|"
    r"embeddings?|multimodal|copilot|cursor|agentic|ai agents?|open[- ]weights?|"
    r"inference|vllm|pytorch|jax|cuda|tpu|language models?|reasoning models?|"
    r"text-to-\w+|speech recognition|computer vision|robotics?|ml)\b",
    re.I,
)

# Sarlavhadagi kalit so'zlar uchun qo'shimcha ball (foydalilikka qarab)
KEYWORD_BOOSTS = [
    (r"\b(releas\w*|launch\w*|introduc\w*|announc\w*|unveil\w*|now available|ships?)\b", 1.0),
    (r"\b(open[- ]sourc\w*|open[- ]weights?|weights released|apache 2|mit licen[sc]e)\b", 1.0),
    (r"\b(gpt-?\d[\w.]*|o\d|claude|gemini|gemma|llama|qwen|deepseek|mistral|grok|phi-?\d)\b", 0.7),
    (r"\b(benchmark\w*|sota|state[- ]of[- ]the[- ]art|outperform\w*|breakthrough)\b", 0.5),
    (r"\b(paper|research|study|technical report|arxiv)\b", 0.4),
    (r"\b(tutorial|guide|how to|course|explained|from scratch|lessons)\b", 0.4),
    (r"\b(stock|shares|funding|raises|valuation|ipo|lawsuit|sues|sued|layoffs?)\b", -0.7),
]
KEYWORD_BOOSTS = [(re.compile(p, re.I), w) for p, w in KEYWORD_BOOSTS]


# ---------------------------------------------------------------- yordamchilar

def fetch(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def clean_text(s: str | None, limit: int = 280) -> str:
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[: limit - 1].rsplit(" ", 1)[0] + "…"


def parse_date(s: str | None) -> int | None:
    if not s:
        return None
    s = s.strip()
    try:
        dt = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def normalize_url(url: str) -> str:
    p = urllib.parse.urlsplit(url.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query) if not k.lower().startswith(("utm_", "ref"))]
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower().removeprefix("www."),
                                    p.path.rstrip("/"), urllib.parse.urlencode(q), ""))


def title_key(title: str) -> str:
    t = re.sub(r"[^a-z0-9 ]+", " ", title.lower())
    t = re.sub(r"\s+", " ", t).strip()
    return hashlib.sha1(t.encode()).hexdigest()[:16]


def keyword_score(title: str) -> float:
    s = sum(w for rx, w in KEYWORD_BOOSTS if rx.search(title))
    return max(-1.5, min(2.5, s))


def item(title, url, source, weight, published=None, summary="", pop=0.0, pop_label="", discuss=""):
    return {
        "title": clean_text(title, 300), "url": url, "source": source, "weight": weight,
        "published": published, "summary": clean_text(summary), "pop": pop,
        "pop_label": pop_label, "discuss": discuss,
    }


def _child(el, name):
    for c in el:
        if c.tag.split("}")[-1] == name:
            return c
    return None


def _text(el, *names):
    for n in names:
        c = _child(el, n)
        if c is not None and (c.text or "").strip():
            return c.text
    return None


# ---------------------------------------------------------------- manbalar

def from_rss(name, url, weight, need_filter):
    root = ET.fromstring(fetch(url))
    entries = [e for e in root.iter() if e.tag.split("}")[-1] in ("item", "entry")]
    out = []
    for e in entries[:60]:
        title = _text(e, "title") or ""
        link = None
        for c in e:
            if c.tag.split("}")[-1] == "link":
                if c.text and c.text.strip():
                    link = c.text.strip()
                    break
                if c.get("href") and c.get("rel", "alternate") == "alternate":
                    link = c.get("href")
                    break
        if not title or not link:
            continue
        summary = _text(e, "description", "summary", "content", "encoded") or ""
        if need_filter and not AI_RE.search(title + " " + summary[:500]):
            continue
        pub = parse_date(_text(e, "pubDate", "published", "updated", "date"))
        out.append(item(title, link, name, weight, pub, summary))
    return out


def from_hackernews():
    since = int(time.time()) - WEEK
    url = ("https://hn.algolia.com/api/v1/search_by_date?tags=story&hitsPerPage=1000"
           f"&numericFilters=created_at_i>{since},points>40")
    data = json.loads(fetch(url))
    out = []
    for h in data.get("hits", []):
        title = h.get("title") or ""
        if not AI_RE.search(title):
            continue
        pts, com = h.get("points") or 0, h.get("num_comments") or 0
        discuss = f"https://news.ycombinator.com/item?id={h['objectID']}"
        out.append(item(title, h.get("url") or discuss, "Hacker News", HN_WEIGHT,
                        h.get("created_at_i"), "",
                        min(6.0, 2.0 * math.log10(1 + pts)) + min(1.0, 0.3 * math.log10(1 + com)),
                        f"{pts} ball · {com} izoh", discuss))
    return out


def from_reddit(sub, weight):
    data = json.loads(fetch(f"https://www.reddit.com/{sub}/top.json?t=week&limit=50"))
    out = []
    for c in data["data"]["children"]:
        d = c["data"]
        if d.get("stickied") or d.get("score", 0) < 50:
            continue
        discuss = "https://www.reddit.com" + d["permalink"]
        url = d.get("url_overridden_by_dest") or discuss
        out.append(item(d["title"], url, sub, weight, int(d["created_utc"]), d.get("selftext", ""),
                        min(5.0, 1.8 * math.log10(1 + d["score"])),
                        f"{d['score']} ovoz · {d.get('num_comments', 0)} izoh", discuss))
    return out


def from_hf_papers():
    data = json.loads(fetch("https://huggingface.co/api/daily_papers?limit=100"))
    out = []
    for p in data:
        paper = p.get("paper", p)
        up = paper.get("upvotes", 0) or 0
        if up < 10:
            continue
        link = f"https://huggingface.co/papers/{paper['id']}"
        pub = parse_date(p.get("publishedAt") or paper.get("publishedAt"))
        out.append(item(paper.get("title", ""), link, "HF Papers", HF_PAPERS_WEIGHT, pub,
                        paper.get("summary", ""), min(5.0, 2.2 * math.log10(1 + up)),
                        f"{up} ovoz · maqola", f"https://arxiv.org/abs/{paper['id']}"))
    return out


def collect():
    jobs = [(f"RSS {n}", from_rss, (n, u, w, f)) for n, u, w, f in RSS_SOURCES]
    jobs += [("Hacker News", from_hackernews, ())]
    jobs += [(s, from_reddit, (s, w)) for s, w in REDDIT_SUBS]
    jobs += [("HF Papers", from_hf_papers, ())]
    items, status = [], {}
    with ThreadPoolExecutor(max_workers=12) as ex:
        futures = {ex.submit(fn, *args): label for label, fn, args in jobs}
        for fut, label in futures.items():
            try:
                got = fut.result()
                items.extend(got)
                status[label] = len(got)
            except Exception as e:  # bitta manba ishlamasa, qolganlari davom etadi
                status[label] = f"xato: {type(e).__name__}"
    return items, status


# ---------------------------------------------------------------- baza

SCHEMA = """
CREATE TABLE IF NOT EXISTS news (
  id TEXT PRIMARY KEY, url_key TEXT, title TEXT, url TEXT, source TEXT,
  sources TEXT, summary TEXT, published INTEGER, first_seen INTEGER,
  weight REAL, pop REAL, pop_label TEXT, discuss TEXT, kw REAL,
  notified INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS news_url ON news(url_key);
"""


def save(con, items):
    now = int(time.time())
    new = 0
    for it in items:
        pub = it["published"]
        if pub is None or pub > now + 3600:
            pub = now
        if pub < now - WEEK:
            continue
        tk, uk = title_key(it["title"]), normalize_url(it["url"])
        row = con.execute("SELECT id, sources, pop, weight, summary, discuss, pop_label FROM news "
                          "WHERE id=? OR url_key=?", (tk, uk)).fetchone()
        if row:
            rid, sources, pop, weight, summary, discuss, pop_label = row
            sources = json.loads(sources)
            if it["source"] not in sources:
                sources.append(it["source"])
            better = it["pop"] >= pop
            con.execute(
                "UPDATE news SET sources=?, pop=?, pop_label=?, weight=?, summary=?, discuss=? WHERE id=?",
                (json.dumps(sources), max(pop, it["pop"]), it["pop_label"] if better and it["pop_label"] else pop_label,
                 max(weight, it["weight"]), summary or it["summary"], discuss or it["discuss"], rid))
        else:
            con.execute(
                "INSERT INTO news (id,url_key,title,url,source,sources,summary,published,first_seen,"
                "weight,pop,pop_label,discuss,kw) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (tk, uk, it["title"], it["url"], it["source"], json.dumps([it["source"]]), it["summary"],
                 pub, now, it["weight"], it["pop"], it["pop_label"], it["discuss"], keyword_score(it["title"])))
            new += 1
    con.execute("DELETE FROM news WHERE published < ?", (now - 30 * DAY,))
    con.commit()
    return new


def load(con, since):
    rows = con.execute("SELECT id,title,url,source,sources,summary,published,weight,pop,pop_label,discuss,kw,notified "
                       "FROM news WHERE published >= ?", (since,)).fetchall()
    keys = "id title url source sources summary published weight pop pop_label discuss kw notified".split()
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        d["sources"] = json.loads(d["sources"])
        d["kind"] = kind(d)
        d["score"] = round(d["weight"] + d["pop"] + d["kw"] + 0.8 * (len(d["sources"]) - 1), 2)
        out.append(d)
    return sorted(out, key=lambda d: d["score"], reverse=True)


KIND_RULES = [
    ("Qo'llanma", re.compile(r"\b(tutorial|guide|how to|how i|course|explained|from scratch|lessons|walkthrough|cookbook)\b", re.I)),
    ("Tadqiqot", re.compile(r"\b(paper|arxiv|study|technical report|benchmark\w*|research)\b", re.I)),
    ("Yangi reliz", re.compile(r"\b(releas\w*|launch\w*|introduc\w*|announc\w*|unveil\w*|now available|open[- ]sourc\w*|"
                               r"open[- ]weights?|gpt-?\d[\w.]*|claude \w+ \d|gemini \d|llama \d|qwen\d?|deepseek[- ]\w+)\b", re.I)),
]


def kind(d) -> str:
    """Yangilik turi: Qo'llanma / Tadqiqot / Yangi reliz / Yangilik."""
    if "HF Papers" in d["sources"]:
        return "Tadqiqot"
    for name, rx in KIND_RULES:
        if rx.search(d["title"]):
            return name
    return "Yangilik"


def top(items, n=TOP_N):
    picked, per_source = [], {}
    for it in items:
        s = it["source"]
        if per_source.get(s, 0) >= MAX_PER_SOURCE:
            continue
        per_source[s] = per_source.get(s, 0) + 1
        picked.append(it)
        if len(picked) == n:
            return picked
    # cheklov tufayli 10 ga to'lmasa, qolganini eng yuqori balllilar bilan to'ldiramiz
    rest = [it for it in items if it not in picked]
    picked += rest[: n - len(picked)]
    return sorted(picked, key=lambda d: d["score"], reverse=True)


# ---------------------------------------------------------------- natijalar

def write_markdown(daily, weekly):
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now()

    def block(title, items):
        lines = [f"# {title}", ""]
        for i, it in enumerate(items, 1):
            extra = f" — {it['pop_label']}" if it["pop_label"] else ""
            lines.append(f"{i}. [{it['title']}]({it['url']}) · *{', '.join(it['sources'])}*{extra}")
            if it["summary"]:
                lines.append(f"   > {it['summary']}")
        return "\n".join(lines) + "\n"

    (REPORTS_DIR / f"kunlik-{now:%Y-%m-%d}.md").write_text(
        block(f"AI/ML: kunlik top {TOP_N} — {now:%Y-%m-%d}", daily), encoding="utf-8")
    year, week, _ = now.isocalendar()
    (REPORTS_DIR / f"haftalik-{year}-W{week:02d}.md").write_text(
        block(f"AI/ML: haftalik top {TOP_N} — {year}, {week}-hafta", weekly), encoding="utf-8")


def write_html(daily, weekly, recent, status):
    payload = {
        "updated": int(time.time()),
        "daily": daily, "weekly": weekly, "recent": recent,
        "status": status, "repo": REPO_URL,
    }
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    HTML_PATH.write_text(TEMPLATE.replace("__DATA__", data), encoding="utf-8")


def notify(con, daily):
    fresh = [it for it in daily if not it["notified"]]
    if not fresh or sys.platform != "darwin":  # bildirishnoma faqat macOS da
        return
    con.executemany("UPDATE news SET notified=1 WHERE id=?", [(it["id"],) for it in fresh])
    con.commit()
    msg = fresh[0]["title"][:150].replace('"', "'").replace("\\", "")
    title = f"AI yangiliklar: top 10 ga {len(fresh)} ta yangi"
    subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}" sound name "Glass"'],
                   check=False, capture_output=True)


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    quiet = "--quiet" in sys.argv
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)

    items, status = collect()
    new = save(con, items)

    now = int(time.time())
    recent = load(con, now - DAY)
    daily, weekly = top(recent), top(load(con, now - WEEK))

    write_html(daily, weekly, recent[:60], status)
    write_markdown(daily, weekly)
    if not quiet:
        notify(con, daily)
    else:
        con.executemany("UPDATE news SET notified=1 WHERE id=?", [(it["id"],) for it in daily])
        con.commit()

    ok = sum(1 for v in status.values() if isinstance(v, int))
    print(f"[{datetime.now():%Y-%m-%d %H:%M}] {ok}/{len(status)} manba ishladi, "
          f"{len(items)} ta topildi, {new} ta yangi. Sahifa: {HTML_PATH}")
    for k, v in status.items():
        if not isinstance(v, int):
            print(f"   ! {k}: {v}")
    if "--open" in sys.argv:
        subprocess.run(["open", str(HTML_PATH)], check=False)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="uz">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI/ML yangiliklar — kunlik va haftalik top 10</title>
<meta name="description" content="Sun'iy intellekt va mashinali o'rganish bo'yicha eng muhim yangiliklar. Har 3 soatda yangilanadi.">
<style>
  :root {
    --bg: #fafaf8; --card: #fff; --ink: #18181b; --soft: #52525b; --muted: #8a8a93; --line: #e7e5e0;
    --accent: #2563eb;
    --t-reliz: #1d4ed8; --t-reliz-bg: #e6eeff;
    --t-tadq: #7c3aed; --t-tadq-bg: #f1eaff;
    --t-qoll: #047857; --t-qoll-bg: #e3f6ee;
    --t-yang: #52525b; --t-yang-bg: #f0f0ee;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #111113; --card: #1a1a1d; --ink: #f2f2f0; --soft: #b4b4ba; --muted: #7d7d86; --line: #2a2a2e;
      --accent: #7aa2ff;
      --t-reliz: #93b4ff; --t-reliz-bg: #1c2742;
      --t-tadq: #c4a6ff; --t-tadq-bg: #2a2042;
      --t-qoll: #6ee7b7; --t-qoll-bg: #12302a;
      --t-yang: #b4b4ba; --t-yang-bg: #26262a;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--ink);
         font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
         -webkit-font-smoothing: antialiased; }
  a { color: inherit; }
  .wrap { max-width: 760px; margin: 0 auto; padding: 0 20px; }

  header { padding: 48px 0 8px; }
  h1 { font-size: 32px; line-height: 1.15; margin: 0 0 10px; letter-spacing: -0.025em; }
  .lead { color: var(--soft); margin: 0; max-width: 560px; }
  .updated { color: var(--muted); font-size: 13.5px; margin: 14px 0 0; display: flex; align-items: center; gap: 8px; }
  .live { width: 8px; height: 8px; border-radius: 50%; background: #22c55e; box-shadow: 0 0 0 3px #22c55e33; }

  .tabs { display: inline-flex; gap: 4px; padding: 4px; margin: 28px 0 6px; background: var(--card);
          border: 1px solid var(--line); border-radius: 12px; flex-wrap: wrap; }
  .tabs button { border: 0; background: none; font: inherit; font-size: 14.5px; font-weight: 500;
                 color: var(--soft); padding: 8px 16px; border-radius: 9px; cursor: pointer; }
  .tabs button:hover { color: var(--ink); }
  .tabs button[aria-selected="true"] { background: var(--ink); color: var(--bg); }
  .note { color: var(--muted); font-size: 14px; margin: 10px 0 18px; }

  .legend { display: flex; gap: 8px; flex-wrap: wrap; margin: 0 0 18px; }

  ol { list-style: none; margin: 0; padding: 0; }
  li { display: grid; grid-template-columns: 40px 1fr; gap: 14px; padding: 18px 0; border-top: 1px solid var(--line); }
  li:first-child { border-top: 0; }
  .num { font-size: 22px; font-weight: 700; color: var(--muted); text-align: right; line-height: 1.3;
         font-variant-numeric: tabular-nums; }
  li.podium .num { color: var(--ink); }
  .tag { display: inline-block; font-size: 12px; font-weight: 600; padding: 2px 9px; border-radius: 99px; }
  .tag.reliz { color: var(--t-reliz); background: var(--t-reliz-bg); }
  .tag.tadq  { color: var(--t-tadq);  background: var(--t-tadq-bg); }
  .tag.qoll  { color: var(--t-qoll);  background: var(--t-qoll-bg); }
  .tag.yang  { color: var(--t-yang);  background: var(--t-yang-bg); }
  .title { display: block; margin: 6px 0 4px; font-size: 18px; font-weight: 650; line-height: 1.35;
           text-decoration: none; letter-spacing: -0.01em; }
  .title:hover { color: var(--accent); text-decoration: underline; text-underline-offset: 3px; }
  .sum { margin: 0 0 8px; color: var(--soft); font-size: 14.5px;
         display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .meta { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 13px; color: var(--muted); }
  .meta b { color: var(--soft); font-weight: 600; }
  .meta a { color: var(--accent); text-decoration: none; }
  .meta a:hover { text-decoration: underline; }
  .empty { color: var(--muted); padding: 40px 0; text-align: center; }

  footer { margin: 48px 0 0; padding: 28px 0 56px; border-top: 1px solid var(--line); color: var(--muted); font-size: 14px; }
  footer h2 { font-size: 15px; color: var(--ink); margin: 0 0 8px; }
  footer p { margin: 0 0 12px; }
  footer a { color: var(--accent); }

  @media (max-width: 560px) {
    header { padding-top: 32px; }
    h1 { font-size: 26px; }
    li { grid-template-columns: 26px 1fr; gap: 10px; }
    .num { font-size: 18px; }
    .title { font-size: 16.5px; }
    .tabs { display: flex; }
    .tabs button { flex: 1; padding: 8px 10px; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>AI/ML yangiliklar</h1>
    <p class="lead">Sun'iy intellekt va mashinali o'rganish bo'yicha eng muhim yangiliklar.
      Laboratoriya bloglari, tadqiqotlar va texnologiya nashrlaridan saralanadi.</p>
    <p class="updated"><span class="live"></span><span id="updated"></span></p>
  </header>

  <main>
    <div class="tabs" role="tablist">
      <button role="tab" data-tab="daily" aria-selected="true">Bugun</button>
      <button role="tab" data-tab="weekly" aria-selected="false">Shu hafta</button>
      <button role="tab" data-tab="recent" aria-selected="false">Barchasi</button>
    </div>
    <p class="note" id="note"></p>
    <div class="legend">
      <span class="tag reliz">Yangi reliz</span>
      <span class="tag tadq">Tadqiqot</span>
      <span class="tag qoll">Qo'llanma</span>
      <span class="tag yang">Yangilik</span>
    </div>
    <ol id="list"></ol>
  </main>

  <footer>
    <h2>Yangiliklar qanday tanlanadi?</h2>
    <p>Har bir yangilikka ball beriladi: manba qanchalik ishonchli (masalan, OpenAI yoki DeepMind blogi),
       qancha odam ovoz bergan va muhokama qilgan (Hacker News, Hugging Face), sarlavhada yangi model,
       ochiq kod yoki qo'llanma bormi va nechta manbada chiqqani. Top 10 da bitta manbadan ko'pi bilan 3 ta bo'ladi.</p>
    <p id="sources"></p>
    <p id="archive"></p>
  </footer>
</div>
<script>
const DATA = __DATA__;
const NOTES = {
  daily: "So'nggi 24 soatdagi eng muhim 10 ta yangilik.",
  weekly: "So'nggi 7 kundagi eng muhim 10 ta yangilik.",
  recent: "So'nggi 24 soatda chiqqan barcha yangiliklar, muhimlik bo'yicha tartiblangan.",
};
const KIND_CLASS = {"Yangi reliz": "reliz", "Tadqiqot": "tadq", "Qo'llanma": "qoll", "Yangilik": "yang"};
const list = document.getElementById("list");

function ago(ts) {
  const m = Math.max(1, Math.round((Date.now() / 1000 - ts) / 60));
  if (m < 60) return m + " daqiqa oldin";
  const h = Math.round(m / 60);
  if (h < 24) return h + " soat oldin";
  const d = Math.round(h / 24);
  return d === 1 ? "kecha" : d + " kun oldin";
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function host(u) { try { return new URL(u).hostname.replace(/^www\./, ""); } catch { return ""; } }

function render(tab) {
  document.getElementById("note").textContent = NOTES[tab];
  const items = DATA[tab];
  if (!items.length) { list.innerHTML = '<p class="empty">Hozircha yangilik yo\'q. Keyinroq qaytib ko\'ring.</p>'; return; }
  list.innerHTML = items.map((it, i) => `
    <li class="${i < 3 ? "podium" : ""}">
      <div class="num">${i + 1}</div>
      <div>
        <span class="tag ${KIND_CLASS[it.kind] || "yang"}">${esc(it.kind)}</span>
        <a class="title" href="${esc(it.url)}" target="_blank" rel="noopener">${esc(it.title)}</a>
        ${it.summary ? `<p class="sum">${esc(it.summary)}</p>` : ""}
        <div class="meta">
          <span><b>${esc(it.sources.join(", "))}</b></span>
          <span>${ago(it.published)}</span>
          ${it.pop_label ? `<span>${esc(it.pop_label)}</span>` : ""}
          ${host(it.url) ? `<span>${esc(host(it.url))}</span>` : ""}
          ${it.discuss ? `<a href="${esc(it.discuss)}" target="_blank" rel="noopener">Muhokama →</a>` : ""}
        </div>
      </div>
    </li>`).join("");
}

document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => {
  document.querySelectorAll(".tabs button").forEach(x => x.setAttribute("aria-selected", x === b));
  render(b.dataset.tab);
});

const up = new Date(DATA.updated * 1000);
const pad = n => String(n).padStart(2, "0");
document.getElementById("updated").textContent =
  `Yangilandi: ${pad(up.getDate())}.${pad(up.getMonth() + 1)}.${up.getFullYear()}, ${pad(up.getHours())}:${pad(up.getMinutes())}` +
  ` (${ago(DATA.updated)}) · har 3 soatda yangilanadi`;
const ok = Object.entries(DATA.status).filter(([, v]) => typeof v === "number").map(([k]) => k.replace(/^RSS /, ""));
document.getElementById("sources").textContent = `Manbalar (${ok.length}): ${ok.join(", ")}.`;
if (DATA.repo) document.getElementById("archive").innerHTML =
  `Kunlik va haftalik top 10 arxivi: <a href="${esc(DATA.repo)}/tree/main/hisobotlar" target="_blank" rel="noopener">GitHub'dagi hisobotlar</a>.`;
render("daily");
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
