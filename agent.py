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

import gzip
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
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

# ---------------------------------------------------------------- sozlamalar

HERE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("AI_NEWS_DIR", HERE)).expanduser()
DB_PATH = DATA_DIR / "news.db"
HTML_PATH = DATA_DIR / "index.html"
REPORTS_DIR = Path(os.environ.get("AI_NEWS_REPORTS", DATA_DIR / "hisobotlar")).expanduser()
REPO_URL = os.environ.get("AI_NEWS_REPO", "")  # saytdagi arxiv havolasi uchun (ixtiyoriy)
SITE_URL = os.environ.get("AI_NEWS_SITE", "")  # Telegram xabaridagi sayt havolasi (ixtiyoriy)

# Telegram kanal (ixtiyoriy). Token bo'lmasa, hech narsa yuborilmaydi.
TG_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TG_CHANNEL = os.environ.get("TELEGRAM_CHANNEL", "").strip()  # masalan: @ai_yangiliklar_uz
if TG_CHANNEL and not TG_CHANNEL.startswith(("@", "-")):
    TG_CHANNEL = "@" + TG_CHANNEL.removeprefix("https://t.me/").removeprefix("t.me/")
TG_STATE = Path(os.environ.get("AI_NEWS_TG_STATE", DATA_DIR / "telegram.json")).expanduser()
TG_DAILY_HOUR = 8                    # kunlik top 10: shu soatdan keyingi birinchi ishga tushishda
TG_WEEKLY_DAY, TG_WEEKLY_HOUR = 6, 20  # haftalik top 10: yakshanba, 20:00 dan keyin
KINDS = ("release", "research", "guide")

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

# GitHub: so'nggi 7 kunda yaratilgan va eng ko'p yulduz olgan AI loyihalari
GITHUB_WEIGHT = 1.0
GITHUB_TOPICS = ("llm", "machine-learning", "ai-agents", "generative-ai")
GITHUB_MIN_STARS = 50

# arXiv: Hacker News'da muhokama qilinayotgan AI maqolalari (toifasi arXiv API'dan tekshiriladi)
ARXIV_WEIGHT = 1.4
ARXIV_AI_CATS = {"cs.LG", "cs.AI", "cs.CL", "cs.CV", "cs.NE", "cs.RO", "cs.IR", "cs.MA", "stat.ML"}
ARXIV_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})", re.I)

# RSS lentasi yo'q saytlar: yangiliklar sahifasidagi havolalar + har bir maqola sahifasidan sana
# (nom, ro'yxat sahifasi, maqola havolasi naqshi, sayt manzili, og'irlik)
PAGE_SOURCES = [
    ("Anthropic", "https://www.anthropic.com/news", r'href="(?:https://www\.anthropic\.com)?(/news/[a-z0-9-]+)"',
     "https://www.anthropic.com", 4.0),
    ("Meta AI", "https://ai.meta.com/blog/", r'href="(?:https://ai\.meta\.com)?(/blog/[a-z0-9-]+/?)"',
     "https://ai.meta.com", 3.5),
]
PAGE_MAX_ARTICLES = 12

SOURCE_WEIGHTS = {n: w for n, _, w, _ in RSS_SOURCES} | {n: w for n, *_, w in PAGE_SOURCES} | {
    "Hacker News": HN_WEIGHT, "HF Papers": HF_PAPERS_WEIGHT, "GitHub": GITHUB_WEIGHT, "arXiv": ARXIV_WEIGHT,
} | dict(REDDIT_SUBS)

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

def fetch(url: str, timeout: int = 20, headers: dict | None = None) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read()
    # ba'zi saytlar (masalan, DeepMind) so'ralmasa ham gzip bilan siqib yuboradi
    return gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data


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
        if not AI_RE.search(title) or ARXIV_ID_RE.search(h.get("url") or ""):
            continue
        pts, com = h.get("points") or 0, h.get("num_comments") or 0
        discuss = f"https://news.ycombinator.com/item?id={h['objectID']}"
        out.append(item(title, h.get("url") or discuss, "Hacker News", HN_WEIGHT,
                        h.get("created_at_i"), h.get("story_text") or "",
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


def from_github():
    """GitHub'da tez mashhur bo'layotgan yangi AI loyihalari."""
    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):  # GitHub Actions'da limit kattaroq bo'lishi uchun
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    repos, errors = {}, []
    for topic in GITHUB_TOPICS:
        q = urllib.parse.quote(f"created:>{since} topic:{topic} stars:>={GITHUB_MIN_STARS}")
        try:
            data = json.loads(fetch(f"https://api.github.com/search/repositories?q={q}&sort=stars&order=desc"
                                    "&per_page=25", headers=headers))
        except Exception as e:  # limitga yetsak, olinganlari bilan davom etamiz
            errors.append(e)
            continue
        for r in data.get("items", []):
            repos[r["full_name"]] = r
    if errors and not repos:
        raise errors[0]
    # har bir muallifdan va bir xil nomli loyihalardan (nusxalar) faqat eng mashhuri
    best, names = {}, {}
    for r in sorted(repos.values(), key=lambda r: -r["stargazers_count"]):
        owner, name = r["owner"]["login"].lower(), r["name"].lower()
        if owner not in best and name not in names:
            best[owner] = names[name] = r
    out = []
    for r in best.values():
        desc = clean_text(r.get("description") or "", 400)
        short = desc if len(desc) <= 110 else desc[:109].rsplit(" ", 1)[0] + "…"
        title = f"{r['full_name']}: {short}" if short else r["full_name"]
        stars = r.get("stargazers_count", 0)
        lang = f" · {r['language']}" if r.get("language") else ""
        out.append(item(title, r["html_url"], "GitHub", GITHUB_WEIGHT, parse_date(r.get("created_at")),
                        desc, min(5.0, max(0.0, 2.2 * math.log10(1 + stars) - 2.4)), f"★ {stars}{lang}"))
        # 50 yulduz ≈ 1.4 ball, 500 ≈ 3.5, 5000+ = 5 (HN'dagi 100 ball ≈ 4 bilan solishtiring)
    return out


def from_arxiv():
    """Hacker News'da muhokama qilinayotgan arXiv maqolalari (faqat AI toifalari)."""
    since = int(time.time()) - WEEK
    url = ("https://hn.algolia.com/api/v1/search?query=arxiv.org&restrictSearchableAttributes=url&tags=story"
           f"&hitsPerPage=200&numericFilters=created_at_i>{since},points>15")
    hits = {}
    for h in json.loads(fetch(url)).get("hits", []):
        m = ARXIV_ID_RE.search(h.get("url") or "")
        if m and (m.group(1) not in hits or (h.get("points") or 0) > (hits[m.group(1)].get("points") or 0)):
            hits[m.group(1)] = h
    if not hits:
        return []
    feed = ET.fromstring(fetch("https://export.arxiv.org/api/query?max_results=200&id_list=" + ",".join(hits)))
    out = []
    for e in feed:
        if e.tag.split("}")[-1] != "entry":
            continue
        m = ARXIV_ID_RE.search(_text(e, "id") or "")
        cats = {c.get("term") for c in e if c.tag.split("}")[-1] == "category"}
        if not m or m.group(1) not in hits or not cats & ARXIV_AI_CATS:
            continue
        h = hits[m.group(1)]
        pts, com = h.get("points") or 0, h.get("num_comments") or 0
        out.append(item(_text(e, "title") or h.get("title", ""), f"https://arxiv.org/abs/{m.group(1)}", "arXiv",
                        ARXIV_WEIGHT, h.get("created_at_i"), _text(e, "summary") or "",
                        min(6.0, 2.0 * math.log10(1 + pts)) + min(1.0, 0.3 * math.log10(1 + com)),
                        f"{pts} ball · {com} izoh (HN)", f"https://news.ycombinator.com/item?id={h['objectID']}"))
    return out


MONTH_DATE_RE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{1,2}), (\d{4})\b")


def page_meta(page: str) -> dict:
    found = {}
    for tag in META_TAG.findall(page):
        a = {k.lower(): v for k, v in META_ATTR.findall(tag)}
        key = (a.get("property") or a.get("name") or "").lower()
        if key and a.get("content"):
            found.setdefault(key, html.unescape(a["content"]).strip())
    return found


def from_pages(name, list_url, link_pattern, base, weight):
    """RSS'siz sayt: ro'yxat sahifasidan havolalar, har bir maqoladan sarlavha, sana va tavsif."""
    page = fetch(list_url).decode("utf-8", "ignore")
    site_desc = page_meta(page).get("description", "")  # saytning umumiy tavsifi: maqola izohi emas
    texts = {}  # havola -> sahifadagi matnlari (sarlavha, qisqa tavsif)
    for m in re.finditer(r"<a\b[^>]*" + link_pattern + r"[^>]*>(.*?)</a>", page, re.S):
        parts = [clean_text(x, 400) for x in re.split(r"<[^>]+>", m.group(2))]
        texts.setdefault(m.group(1), []).extend(p for p in parts if p)
    # bo'lim havolalari ("Announcements" kabi) qisqa bo'ladi, ularni tashlab yuboramiz
    links = [l for l, t in texts.items() if max((len(x) for x in t), default=0) >= 25][:PAGE_MAX_ARTICLES]

    def article(link):
        url = base + link
        try:
            art = fetch(url, timeout=15).decode("utf-8", "ignore")
        except Exception:
            return None
        meta = page_meta(art)
        pub = parse_date(meta.get("article:published_time"))
        if pub is None:
            m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', art) or re.search(r'<time[^>]*datetime="([^"]+)"', art)
            pub = parse_date(m.group(1)) if m else None
        if pub is None and (m := MONTH_DATE_RE.search(art)):
            try:
                pub = int(datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", "%b %d %Y")
                          .replace(tzinfo=timezone.utc).timestamp())
            except ValueError:
                pub = None
        if pub is None:
            return None  # sanasiz maqolani olmaymiz, aks holda eski maqola "bugungi" bo'lib qoladi
        title = meta.get("og:title") or meta.get("title") or (texts[link] or [""])[0]
        extra = [t for t in texts[link] if t != title and len(t) >= 40]
        desc = max(extra, key=len) if extra else meta.get("og:description") or meta.get("description") or ""
        if site_desc and desc.startswith(site_desc[:60]):
            desc = ""
        return item(title, url, name, weight, pub, desc)

    with ThreadPoolExecutor(max_workers=6) as ex:
        out = [it for it in ex.map(article, links) if it]
    # hamma maqolada bir xil tavsif bo'lsa (sayt haqidagi umumiy matn), uni olib tashlaymiz
    counts = {}
    for it in out:
        counts[it["summary"]] = counts.get(it["summary"], 0) + 1
    for it in out:
        if it["summary"] and counts[it["summary"]] > 1:
            it["summary"] = ""
    return out


def collect():
    jobs = [(f"RSS {n}", from_rss, (n, u, w, f)) for n, u, w, f in RSS_SOURCES]
    jobs += [("Hacker News", from_hackernews, ())]
    jobs += [(s, from_reddit, (s, w)) for s, w in REDDIT_SUBS]
    jobs += [("HF Papers", from_hf_papers, ()), ("GitHub", from_github, ()), ("arXiv", from_arxiv, ())]
    jobs += [(n, from_pages, (n, u, p, b, w)) for n, u, p, b, w in PAGE_SOURCES]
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
NEW_COLUMNS = {"title_uz": "TEXT", "summary_uz": "TEXT", "desc_tried": "INTEGER DEFAULT 0",
               "points": "TEXT", "points_uz": "TEXT", "points_tried": "INTEGER DEFAULT 0"}


def migrate(con):
    have = {r[1] for r in con.execute("PRAGMA table_info(news)")}
    for col, typ in NEW_COLUMNS.items():
        if col not in have:
            con.execute(f"ALTER TABLE news ADD COLUMN {col} {typ}")
    con.commit()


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
                "UPDATE news SET sources=?, pop=?, pop_label=?, weight=?, summary=?, discuss=?, "
                "summary_uz=CASE WHEN summary=? THEN summary_uz ELSE NULL END WHERE id=?",
                (json.dumps(sources), max(pop, it["pop"]), it["pop_label"] if better and it["pop_label"] else pop_label,
                 max(weight, it["weight"]), summary or it["summary"], discuss or it["discuss"],
                 summary or it["summary"], rid))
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


BARE_URL = re.compile(r"\s*(https?://\S+\s*)+")


def load(con, since):
    keys = ("id title url source sources summary published first_seen weight pop pop_label discuss kw notified "
            "title_uz summary_uz desc_tried points points_uz points_tried").split()
    rows = con.execute(f"SELECT {','.join(keys)} FROM news WHERE published >= ?", (since,)).fetchall()
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        # eng ishonchli manba birinchi turadi (saytda va Telegram'da shu nom ko'rsatiladi)
        d["sources"] = sorted(json.loads(d["sources"]), key=lambda s: -SOURCE_WEIGHTS.get(s, 0))
        if BARE_URL.fullmatch(d["summary"] or ""):  # izoh o'rniga faqat havola bo'lsa (HN'da uchraydi)
            d["summary"] = d["summary_uz"] = ""
        d["points"] = json.loads(d["points"] or "[]")
        d["points_uz"] = json.loads(d["points_uz"] or "[]")
        d["kind"] = kind(d)
        d["score"] = round(d["weight"] + d["pop"] + d["kw"] + 0.8 * (len(d["sources"]) - 1), 2)
        out.append(d)
    return sorted(out, key=lambda d: d["score"], reverse=True)


# Yangilik turlari (saytdagi filtr va Telegram uchun): release / research / guide / news
GUIDE_RE = re.compile(
    r"\b(tutorial|guide|how to|how i|how we|course|explained|explainer|from scratch|lessons|walkthrough|"
    r"cookbook|hands-on|step[- ]by[- ]step|best practices|tips|deep dive|primer|building|build an?|"
    r"fine-?tun(e|ing)|deploy(ing)?|optimi[sz]ing|getting started|introduction to)\b", re.I)
RELEASE_RE = re.compile(
    r"\b(releas(e|es|ed|ing)|launch(es|ed|ing)?|introduc(es|ed|ing)|announc(es|ed|ing)|unveil(s|ed)?|"
    r"now available|available (now|today)|rolls? out|rolling out|debuts?|open-sources|ships|"
    r"meet|say hello to|show hn)\b|\b(gpt|claude|gemini|gemma|llama|qwen|deepseek|mistral|grok|phi)[- ]?v?\d", re.I)
RESEARCH_RE = re.compile(
    r"\b(paper|arxiv|study|studies|technical report|benchmark\w*|researchers?|we find|findings|"
    r"evaluat(e|ing|ion)|dataset|state[- ]of[- ]the[- ]art|sota)\b", re.I)
RESEARCH_SOURCES = {"HF Papers", "BAIR (Berkeley)", "Google Research", "Microsoft Research", "Import AI"}
GUIDE_SOURCES = {"Hugging Face", "NVIDIA Developer"}


def kind(d) -> str:
    """Yangilik turi: release (yangi model/vosita), research, guide (qo'llanma) yoki news."""
    title, sources = d["title"], set(d["sources"])
    if "HF Papers" in sources or "arxiv.org" in d["url"]:
        return "research"
    if "GitHub" in sources:
        return "release"
    if GUIDE_RE.search(title):
        return "guide"
    if RELEASE_RE.search(title):
        return "release"
    if RESEARCH_RE.search(title) or sources & RESEARCH_SOURCES:
        return "research"
    if sources & GUIDE_SOURCES:
        return "guide"
    return "news"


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


# ---------------------------------------------------------------- izoh va tarjima

META_TAG = re.compile(r"<meta\b[^>]*>", re.I)
META_ATTR = re.compile(r'([\w:-]+)\s*=\s*["\']([^"\']*)["\']')
NO_DESC_HOSTS = ("news.ycombinator.com", "twitter.com", "x.com", "reddit.com")


def get_page(url: str, limit: int = 1_500_000) -> str:
    """Maqola sahifasining HTML matni ("" — sahifa yo'q yoki HTML emas)."""
    if any(h in urllib.parse.urlsplit(url).netloc for h in NO_DESC_HOSTS) or url.lower().endswith(".pdf"):
        return ""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=12) as r:
        if "html" not in (r.headers.get("Content-Type") or ""):
            return ""
        raw = r.read(limit)
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError):  # chegarada kesilgan bo'lishi mumkin
            return ""
    return raw.decode("utf-8", "ignore")


def page_description(page: str, limit: int = 280) -> str:
    """Sahifadagi qisqa tavsif (og:description / description)."""
    found = {}
    for tag in META_TAG.findall(page):
        a = {k.lower(): v for k, v in META_ATTR.findall(tag)}
        key = (a.get("property") or a.get("name") or "").lower()
        if key in ("og:description", "description", "twitter:description") and a.get("content"):
            found.setdefault(key, a["content"])
    for key in ("og:description", "description", "twitter:description"):
        desc = clean_text(found.get(key), limit)
        if len(desc) >= 40:  # juda qisqa tavsiflar foydasiz
            return desc
    return ""


# ---- qisqa xulosa: maqoladagi eng muhim 3 ta gap (AI'siz, so'zlar chastotasi bo'yicha)

NOISE_RE = re.compile(r"<(script|style|noscript|svg|nav|header|footer|aside|form|figure)\b.*?</\1>", re.I | re.S)
ARTICLE_RE = re.compile(r"<(article|main)\b.*?</\1>", re.I | re.S)
PARA_RE = re.compile(r"<(p|li)\b[^>]*>(.*?)</\1>", re.I | re.S)
SENT_SPLIT = re.compile(r"(?<=[.!?])[\"”’)]?\s+(?=[A-Z0-9\"“(])")
JUNK_RE = re.compile(
    r"cookie|subscribe|newsletter|sign up|sign in|log in|all rights reserved|©|click here|javascript|"
    r"privacy|terms of (service|use)|follow us|share this|read more|related (articles|posts)|advertis|"
    r"this (post|article) (was|is) (originally|first)|we('| a)re hiring|contact us|press inquiries|"
    r"arxivlabs|you can also|let us know|leave a comment|sponsor|link post|co-?host|podcast|"
    r"listen (on|to)|episode|transcript", re.I)
NEW_WINDOW = re.compile(r"[\s\u2060]*\(opens in a new (window|tab)\)", re.I)
WORD_RE = re.compile(r"[a-z][a-z0-9'-]+")
STOP = set("""a about above after again against all also am an and any are as at be because been before being
below between both but by can could did do does doing down during each even few for from further get gets got had
has have having he her here hers him his how however i if in into is it its itself just let like made make makes
many may me might more most much must my new no nor not now of off on once one only or other our ours out over own
per same she should since so some still such than that the their them then there these they this those through
to too two under until up upon us use used uses using very via was way we were what when where which while who whom
why will with within without would yet you your""".split())
PAPER_HOSTS = ("arxiv.org",)
POINTS_N = 3


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in SENT_SPLIT.split(text) if s.strip()]


def _good(s: str) -> bool:
    words = WORD_RE.findall(s.lower())
    return (50 <= len(s) <= 320 and s[-1] in ".!?\"”" and len(words) >= 8 and s[0].isupper()
            and not JUNK_RE.search(s) and not re.search(r"https?://|\{|\}|\|", s))


def key_points(page: str, title: str, url: str) -> list[str]:
    """Maqoladan eng ko'p muhim so'z uchragan 3 ta gapni (asl tartibida) tanlaydi."""
    if any(h in url for h in PAPER_HOSTS):  # ilmiy maqola: annotatsiyadan olamiz
        cand = _sentences(page_description(page, 3000))
    else:
        body = NOISE_RE.sub(" ", page)
        blocks = ARTICLE_RE.findall(body)
        if blocks:
            body = max((m for m in ARTICLE_RE.finditer(body)), key=lambda m: len(m.group(0))).group(0)
        paras = [NEW_WINDOW.sub("", clean_text(m.group(2), 5000)) for m in PARA_RE.finditer(body)]
        cand = [s for p in paras[:60] if len(p) >= 60 for s in _sentences(p)]
        if len([s for s in cand if _good(s)]) < POINTS_N:
            cand = _sentences(page_description(page, 3000)) + cand
    # GitHub README'ning boshida loyiha tavsifi, keyin esa o'rnatish yo'riqnomasi bo'ladi
    cand = [s for s in dict.fromkeys(cand) if _good(s)][:8 if "github.com" in url else 40]
    if not cand:
        return []
    toks = [set(w for w in WORD_RE.findall(s.lower()) if w not in STOP and len(w) > 2) for s in cand]
    freq = {}
    for t in toks:
        for w in t:
            freq[w] = freq.get(w, 0) + 1
    top = max(freq.values()) if freq else 1
    title_w = {w for w in WORD_RE.findall(title.lower()) if w not in STOP and len(w) > 2}
    scored = []
    for i, (s, t) in enumerate(zip(cand, toks)):
        if not t:
            continue
        score = sum(freq[w] for w in t) / top / len(t) ** 0.6
        score += 0.6 * len(t & title_w) / (len(title_w) or 1)
        score += 0.4 if i == 0 else 0.2 if i < 4 else 0
        scored.append((score, i, s, t))
    chosen = []
    for score, i, s, t in sorted(scored, reverse=True):
        # bir xil gaplarni takrorlamaymiz
        if all(len(t & c[3]) / len(t | c[3]) < 0.5 for c in chosen):
            chosen.append((score, i, s, t))
        if len(chosen) == POINTS_N:
            break
    return [c[2] for c in sorted(chosen, key=lambda c: c[1])]


# Tarjima qilinmasligi kerak bo'lgan nomlar (aks holda "Gemini" -> "Egizaklar" bo'lib qoladi)
KEEP_NAMES = re.compile(
    r"\b(Gemini|Gemma|Claude(?: Code)?|ChatGPT|Codex|OpenAI|Anthropic|DeepMind|Llama|Mistral|Qwen|DeepSeek|Grok|"
    r"Copilot|Cursor|Sora|Veo|Imagen|Midjourney|Perplexity|Phi|Whisper|Stable Diffusion|Hugging Face|NVIDIA|"
    r"Siri|Alexa|Apple Intelligence|Thinking Machines|Transformers|PyTorch|TensorFlow|JAX|Hacker News|"
    r"Show HN|Ask HN|Astra|Agent Mode|Notebook ?LM|AI Studio|Vertex AI|Bedrock|Azure)\b")


REPO_NAME = re.compile(r"\b[\w.-]+/[\w.-]+\b")  # GitHub "egasi/loyiha" nomlari


# Bir nechta bepul Google manzili: biri "429 Too Many Requests" bersa (GitHub serverlarida bo'ladi), keyingisi
GT_ENDPOINTS = [
    ("https://translate.googleapis.com/translate_a/single", {"client": "gtx", "dt": "t"}),
    ("https://clients5.google.com/translate_a/t", {"client": "dict-chrome-ex"}),
    ("https://translate.google.com/translate_a/single", {"client": "gtx", "dt": "t"}),
]
_gt_blocked: set[str] = set()


def _gt_request(text: str, tl: str) -> str:
    last = None
    for url, params in GT_ENDPOINTS:
        if url in _gt_blocked:
            continue
        q = urllib.parse.urlencode({**params, "sl": "auto", "tl": tl, "q": text})
        try:
            res = json.loads(fetch(f"{url}?{q}", timeout=15))
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (403, 429):
                _gt_blocked.add(url)
            continue
        if "/single" in url:
            return "".join(seg[0] for seg in res[0] if seg and seg[0]).strip()
        first = res[0]  # [["tarjima", "en"]] yoki ["tarjima"]
        return (first[0] if isinstance(first, list) else first).strip()
    raise last or RuntimeError("barcha tarjima manzillari bloklangan")


def gtranslate(text: str, tl: str = "uz") -> str:
    """Google Translate (bepul, kalitsiz) orqali tarjima. Mahsulot nomlari o'zgarmaydi."""
    if not text:
        return ""
    names = []

    def hide(m):
        names.append(m.group(0))
        return f"ZXQ{len(names) - 1}"

    hidden = REPO_NAME.sub(hide, KEEP_NAMES.sub(hide, text))
    out = _gt_request(hidden, tl)
    return re.sub(r"ZXQ(\d+)", lambda m: names[int(m.group(1))] if int(m.group(1)) < len(names) else m.group(0), out)


def enrich(con, items):
    """Ko'rsatiladigan yangiliklarga izoh va qisqa xulosa topadi, o'zbekchaga tarjima qiladi."""
    need = [it for it in items if not it["points_tried"] or (not it["summary"] and not it["desc_tried"])]

    def read(it):
        try:
            page = get_page(it["url"])
            return it, page_description(page), key_points(page, it["title"], it["url"])
        except Exception:
            return it, "", []

    with ThreadPoolExecutor(max_workers=12) as ex:
        for it, desc, points in ex.map(read, need):
            if not it["summary"] and desc:
                con.execute("UPDATE news SET summary=?, summary_uz=NULL WHERE id=?", (desc, it["id"]))
            con.execute("UPDATE news SET points=?, points_uz=NULL, desc_tried=1, points_tried=1 WHERE id=?",
                        (json.dumps(points, ensure_ascii=False) if points else None, it["id"]))
    con.commit()

    rows = {r[0]: r[1:] for r in con.execute(
        f"SELECT id, title, summary, title_uz, summary_uz, points, points_uz FROM news "
        f"WHERE id IN ({','.join('?' * len(items))})", [it["id"] for it in items])}
    jobs = []
    for rid, (title, summary, title_uz, summary_uz, points, points_uz) in rows.items():
        if not title_uz:
            jobs.append((rid, "title_uz", title))
        if summary and not summary_uz:
            jobs.append((rid, "summary_uz", summary))
        if points and not points_uz:
            jobs.append((rid, "points_uz", json.loads(points)))

    errors = []

    def tr(job):
        rid, col, text = job
        try:
            if isinstance(text, list):  # xulosa gaplari: bitta so'rovda, har biri alohida qatorda
                out = [t.strip() for t in gtranslate("\n".join(text)).split("\n") if t.strip()]
                if len(out) != len(text):
                    out = [gtranslate(t) for t in text]
                return rid, col, json.dumps(out, ensure_ascii=False)
            return rid, col, gtranslate(text)
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}"[:120])
            return rid, col, None  # keyingi safar yana urinib ko'riladi

    done = 0
    if jobs and all(tr(j)[2] is None for j in jobs[:3]):  # Google bu serverni bloklagan (masalan, GitHub Actions)
        gh_warning(f"Tarjima ishlamadi (0/{len(jobs)}): {errors[0]}")
        return 0, len(jobs)
    with ThreadPoolExecutor(max_workers=4) as ex:
        for rid, col, text in ex.map(tr, jobs):
            if text:
                con.execute(f"UPDATE news SET {col}=? WHERE id=?", (text, rid))
                done += 1
    con.commit()
    return done, len(jobs)


# ---------------------------------------------------------------- natijalar

def write_markdown(daily, weekly):
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now()

    def block(title, items):
        lines = [f"# {title}", ""]
        for i, it in enumerate(items, 1):
            extra = f" — {it['pop_label']}" if it["pop_label"] else ""
            lines.append(f"{i}. [{it['title']}]({it['url']}) · *{', '.join(it['sources'])}*{extra}")
            for p in it["points"] or ([it["summary"]] if it["summary"] else []):
                lines.append(f"   - {p}")
        return "\n".join(lines) + "\n"

    (REPORTS_DIR / f"kunlik-{now:%Y-%m-%d}.md").write_text(
        block(f"AI/ML: kunlik top {TOP_N} — {now:%Y-%m-%d}", daily), encoding="utf-8")
    year, week, _ = now.isocalendar()
    (REPORTS_DIR / f"haftalik-{year}-W{week:02d}.md").write_text(
        block(f"AI/ML: haftalik top {TOP_N} — {year}, {week}-hafta", weekly), encoding="utf-8")


PAGE_FIELDS = ("id", "title", "title_uz", "summary", "summary_uz", "points", "points_uz", "url", "sources", "published", "first_seen",
               "discuss", "kind", "pop_label")


def build_lists(con, now):
    """Har bir bo'lim (bugun/hafta/barchasi) va tur uchun ro'yxatlar."""
    recent, week = load(con, now - DAY), load(con, now - WEEK)
    lists = {
        "daily": {"all": top(recent)}, "weekly": {"all": top(week)}, "recent": {"all": recent[:60]},
    }
    for k in KINDS:
        lists["daily"][k] = top([it for it in recent if it["kind"] == k])
        lists["weekly"][k] = top([it for it in week if it["kind"] == k])
        lists["recent"][k] = [it for it in recent if it["kind"] == k][:60]
    items = {it["id"]: it for tab in lists.values() for lst in tab.values() for it in lst}
    return lists, items


def write_html(lists, items, status):
    payload = {
        "updated": int(time.time()),
        "items": {i: {k: it[k] for k in PAGE_FIELDS} for i, it in items.items()},
        "lists": {tab: {k: [it["id"] for it in lst] for k, lst in kinds.items()} for tab, kinds in lists.items()},
        "status": status, "repo": REPO_URL, "telegram": TG_CHANNEL if TG_CHANNEL.startswith("@") else "",
    }
    data = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    HTML_PATH.write_text(TEMPLATE.replace("__OG__", og_tags()).replace("__DATA__", data), encoding="utf-8")


def og_tags() -> str:
    """Havola Telegram va boshqa joylarda sarlavha, tavsif va rasm bilan ko'rinishi uchun."""
    title = "AI/ML yangiliklar — kunlik va haftalik top 10"
    desc = "Sun'iy intellekt va mashinali o'rganish bo'yicha eng muhim yangiliklar. Har 3 soatda yangilanadi."
    tags = [("property", "og:type", "website"), ("property", "og:site_name", "AI/ML yangiliklar"),
            ("property", "og:title", title), ("property", "og:description", desc),
            ("property", "og:locale", "uz_UZ"), ("name", "twitter:card", "summary_large_image"),
            ("name", "twitter:title", title), ("name", "twitter:description", desc)]
    if SITE_URL:
        img = SITE_URL.rstrip("/") + "/og.png"
        tags += [("property", "og:url", SITE_URL), ("property", "og:image", img),
                 ("property", "og:image:width", "1200"), ("property", "og:image:height", "630"),
                 ("name", "twitter:image", img)]
    out = [f'<meta {a}="{k}" content="{html.escape(v, quote=True)}">' for a, k, v in tags]
    if SITE_URL:
        out.append(f'<link rel="canonical" href="{html.escape(SITE_URL, quote=True)}">')
    out.append('<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 64 64%22%3E'
               '%3Crect width=%2264%22 height=%2264%22 rx=%2214%22 fill=%22%23111%22/%3E%3Ctext x=%2232%22 y=%2242%22 '
               'font-family=%22Helvetica,Arial,sans-serif%22 font-size=%2228%22 font-weight=%22700%22 fill=%22white%22 '
               'text-anchor=%22middle%22%3EAI%3C/text%3E%3C/svg%3E">')
    return "\n".join(out)


UZ_MONTHS = ("yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul",
             "avgust", "sentyabr", "oktyabr", "noyabr", "dekabr")


def uz_date(d) -> str:
    return f"{d.day}-{UZ_MONTHS[d.month - 1]}"


def tg_message(heading, items) -> str:
    """Telegram uchun HTML xabar: o'zbekcha sarlavhalar va havolalar."""
    lines = [f"<b>{html.escape(heading, quote=False)}</b>", ""]
    for i, it in enumerate(items, 1):
        title = it.get("title_uz") or it["title"]
        lines.append(f'{i}. <a href="{html.escape(it["url"], quote=True)}">{html.escape(title, quote=False)}</a>')
        lines.append(f"<i>{html.escape(it['sources'][0], quote=False)}</i>")
        lines.append("")
    if SITE_URL:
        lines.append(f'🌐 <a href="{html.escape(SITE_URL, quote=True)}">Barcha yangiliklar saytda</a>')
    return "\n".join(lines).strip()


def gh_warning(msg):
    """GitHub Actions sahifasida ko'rinadigan ogohlantirish (lokal ishga tushirishda oddiy matn)."""
    print(f"::warning::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"   ! {msg}")


def tg_send(text) -> bool:
    body = json.dumps({"chat_id": TG_CHANNEL, "text": text, "parse_mode": "HTML",
                       "link_preview_options": {"is_disabled": True}}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read()).get("ok", False)
    except urllib.error.HTTPError as e:  # tokenni chiqarmaslik uchun faqat Telegram javobini ko'rsatamiz
        gh_warning(f"Telegram: {e.code} {e.read().decode('utf-8', 'ignore')[:200]}")
        return False
    except Exception as e:
        gh_warning(f"Telegram: {type(e).__name__}")
        return False


def telegram(daily, weekly, force=False, preview=False):
    """Kunlik top 10 ni har kuni ertalab, haftaliksini yakshanba kechqurun kanalga yuboradi."""
    now = datetime.now()
    year, week, _ = now.isocalendar()
    start = now - timedelta(days=6)
    week_range = (f"{start.day}–{uz_date(now)}" if start.month == now.month
                  else f"{uz_date(start)} – {uz_date(now)}")
    posts = {
        "daily": (f"{now:%Y-%m-%d}", now.hour >= TG_DAILY_HOUR,
                  tg_message(f"🗞 AI/ML: kunning top 10 yangiligi · {uz_date(now)}", daily)),
        "weekly": (f"{year}-W{week:02d}", now.weekday() == TG_WEEKLY_DAY and now.hour >= TG_WEEKLY_HOUR,
                   tg_message(f"🏆 AI/ML: haftaning top 10 yangiligi · {week_range}", weekly)),
    }
    if preview:
        for key, (_, _, text) in posts.items():
            print(f"----- {key} -----\n{text}\n")
        return
    if not (TG_TOKEN and TG_CHANNEL):
        if force or TG_TOKEN or TG_CHANNEL:
            missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", TG_TOKEN), ("TELEGRAM_CHANNEL", TG_CHANNEL)) if not v]
            gh_warning(f"Telegram: {', '.join(missing)} topilmadi, xabar yuborilmadi")
        return
    try:
        state = json.loads(TG_STATE.read_text())
    except (OSError, ValueError):
        state = {}
    for key, (stamp, due, text) in posts.items():
        if key == "weekly" and force:
            continue  # sinov uchun faqat kunlik yuboriladi
        if (force or due) and state.get(key) != stamp:
            if tg_send(text):
                state[key] = stamp
                print(f"   Telegram: {key} top 10 yuborildi")
        elif force and state.get(key) == stamp:
            if tg_send(text):
                print(f"   Telegram: {key} top 10 qayta yuborildi (sinov)")
    TG_STATE.parent.mkdir(parents=True, exist_ok=True)
    TG_STATE.write_text(json.dumps(state, indent=2) + "\n")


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
    migrate(con)

    items, status = collect()
    new = save(con, items)

    now = int(time.time())
    lists, shown = build_lists(con, now)
    tr_ok, tr_all = enrich(con, list(shown.values()))
    lists, shown = build_lists(con, now)  # izoh va tarjimalar bilan qayta o'qiymiz
    daily, weekly = lists["daily"]["all"], lists["weekly"]["all"]

    write_html(lists, shown, status)
    write_markdown(daily, weekly)
    telegram(daily, weekly, force="--telegram-now" in sys.argv, preview="--telegram-preview" in sys.argv)
    if not quiet:
        notify(con, daily)
    else:
        con.executemany("UPDATE news SET notified=1 WHERE id=?", [(it["id"],) for it in daily])
        con.commit()

    ok = sum(1 for v in status.values() if isinstance(v, int))
    print(f"[{datetime.now():%Y-%m-%d %H:%M}] {ok}/{len(status)} manba ishladi, "
          f"{len(items)} ta topildi, {new} ta yangi, {tr_ok}/{tr_all} tarjima. Sahifa: {HTML_PATH}")
    for k, v in status.items():
        if not isinstance(v, int):
            print(f"   ! {k}: {v}")
    if "--open" in sys.argv:
        subprocess.run(["open", str(HTML_PATH)], check=False)


TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AI/ML yangiliklar</title>
<meta name="description" content="Sun'iy intellekt va mashinali o'rganish: kunlik va haftalik top 10 yangilik. Har 3 soatda yangilanadi.">
__OG__
<script>
  // Mavzu sahifa chizilishidan oldin qo'llanadi, aks holda tungi rejimda oq "chaqnash" bo'ladi
  try { if (localStorage.getItem("theme") === "dark") document.documentElement.dataset.theme = "dark"; } catch {}
</script>
<style>
  :root {
    --bg: #fff; --ink: #111; --soft: #333; --muted: #999; --faint: #bbb;
    --line: #eee; --line-2: #f2f2f2; --border: #e5e5e5; --hover-border: #bbb;
    --chip-bg: #fff; --chip-ink: #555; --on: #111; --on-ink: #fff;
    --accent: #2563eb; --sum-bg: #f7f7f7; --read: #9a9a9a;
    --new-bg: #e8f0ff; --new-ink: #1d4ed8;
    --tg: #229ed9; --tg-border: #cfe9f6; --tg-hover: #f0f9fe;
    color-scheme: light;
  }
  :root[data-theme="dark"] {
    --bg: #121214; --ink: #ececec; --soft: #c8c8cc; --muted: #85858d; --faint: #5c5c64;
    --line: #26262b; --line-2: #1f1f23; --border: #303036; --hover-border: #55555d;
    --chip-bg: #121214; --chip-ink: #b4b4ba; --on: #ececec; --on-ink: #121214;
    --accent: #7aa2ff; --sum-bg: #1c1c20; --read: #6c6c74;
    --new-bg: #1c2742; --new-ink: #9db8ff;
    --tg: #5ab8e8; --tg-border: #23465a; --tg-hover: #16242d;
    color-scheme: dark;
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--ink);
         font: 16px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
         -webkit-font-smoothing: antialiased; }
  .wrap { max-width: 680px; margin: 0 auto; padding: 48px 20px 64px; }
  header { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
  h1 { font-size: 24px; margin: 0; letter-spacing: -0.02em; }
  .updated { color: var(--muted); font-size: 13px; margin-top: 4px; }

  .actions { display: flex; gap: 8px; align-items: center; flex: none; }
  .btn { display: inline-flex; align-items: center; justify-content: center; height: 30px; border-radius: 8px;
         border: 1px solid var(--border); background: var(--bg); color: var(--muted); font: inherit;
         font-size: 13px; font-weight: 600; cursor: pointer; text-decoration: none; }
  .btn:hover { border-color: var(--hover-border); color: var(--ink); }
  .theme { width: 32px; padding: 0; }
  .theme svg { width: 16px; height: 16px; }
  .tg { padding: 0 11px; color: var(--tg); border-color: var(--tg-border); }
  .tg:hover { background: var(--tg-hover); color: var(--tg); border-color: var(--tg-border); }
  .lang { display: flex; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; height: 30px; }
  .lang button { border: 0; background: var(--bg); font: inherit; font-size: 13px; font-weight: 600;
                 color: var(--muted); padding: 0 11px; cursor: pointer; }
  .lang button + button { border-left: 1px solid var(--border); }
  .lang button[aria-pressed="true"] { background: var(--on); color: var(--on-ink); }

  .tabs { display: flex; gap: 24px; margin: 28px 0 8px; border-bottom: 1px solid var(--line); }
  .tabs button { border: 0; background: none; font: inherit; font-size: 15px; color: var(--muted); cursor: pointer;
                 padding: 0 0 10px; margin-bottom: -1px; border-bottom: 2px solid transparent; }
  .tabs button:hover { color: var(--ink); }
  .tabs button[aria-selected="true"] { color: var(--ink); font-weight: 600; border-color: var(--ink); }

  .kinds { display: flex; gap: 6px; flex-wrap: wrap; margin: 14px 0 6px; }
  .kinds button { border: 1px solid var(--border); background: var(--chip-bg); font: inherit; font-size: 13px;
                  color: var(--chip-ink); padding: 4px 12px; border-radius: 99px; cursor: pointer; }
  .kinds button:hover { border-color: var(--hover-border); }
  .kinds button[aria-pressed="true"] { background: var(--on); border-color: var(--on); color: var(--on-ink); }

  ol { list-style: none; margin: 0; padding: 0; }
  #list > li { display: flex; gap: 14px; padding: 16px 0; border-bottom: 1px solid var(--line-2); }
  #list > li > div { min-width: 0; }
  .num { flex: 0 0 22px; text-align: right; color: var(--faint); font-weight: 600; font-variant-numeric: tabular-nums; }
  .title { color: var(--ink); font-weight: 600; text-decoration: none; line-height: 1.4; }
  .title:hover { color: var(--accent); }
  li.read .title { color: var(--read); font-weight: 500; }
  .new { display: inline-block; vertical-align: 2px; margin-right: 6px; padding: 1px 7px; border-radius: 99px;
         background: var(--new-bg); color: var(--new-ink); font-size: 11px; font-weight: 700; letter-spacing: .02em; }
  .meta { margin-top: 4px; font-size: 13px; color: var(--muted); }
  .meta a { color: var(--muted); }
  .meta a:hover { color: var(--accent); }
  .link { border: 0; background: none; padding: 0; font: inherit; color: var(--accent); cursor: pointer; }
  .link:hover { text-decoration: underline; }
  .link.plain { color: var(--muted); }
  .link.plain:hover { color: var(--accent); }
  .pts { margin: 8px 0 0; padding: 10px 12px 10px 28px; background: var(--sum-bg); border-radius: 8px;
         font-size: 14.5px; line-height: 1.55; color: var(--soft); }
  .pts li + li { margin-top: 4px; }
  .pts.one { list-style: none; padding-left: 12px; }
  li.read .pts { opacity: .7; }
  .sumbtn { width: 32px; padding: 0; }
  .sumbtn svg { width: 16px; height: 16px; }
  .sumbtn[aria-pressed="true"] { color: var(--ink); border-color: var(--hover-border); }
  .empty { color: var(--muted); padding: 40px 0; text-align: center; }

  footer { margin-top: 32px; font-size: 13px; color: var(--muted); display: flex; gap: 16px; flex-wrap: wrap; }
  footer a { color: var(--muted); }

  .toast { position: fixed; left: 50%; bottom: 24px; transform: translate(-50%, 20px); opacity: 0;
           background: var(--on); color: var(--on-ink); padding: 8px 14px; border-radius: 8px; font-size: 14px;
           transition: opacity .2s, transform .2s; pointer-events: none; }
  .toast.show { opacity: 1; transform: translate(-50%, 0); }

  @media (max-width: 480px) {
    .wrap { padding-top: 32px; }
    header { flex-direction: column; }
  }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1 id="h1"></h1>
      <div class="updated" id="updated"></div>
    </div>
    <div class="actions">
      <a class="btn tg" id="tg" target="_blank" rel="noopener" hidden>Telegram</a>
      <button class="btn sumbtn" id="sumbtn" type="button"></button>
      <button class="btn theme" id="theme" type="button"></button>
      <div class="lang" role="group" aria-label="Language">
        <button data-lang="en">EN</button>
        <button data-lang="uz">UZ</button>
      </div>
    </div>
  </header>

  <div class="tabs" role="tablist">
    <button role="tab" data-tab="daily" aria-selected="true"></button>
    <button role="tab" data-tab="weekly" aria-selected="false"></button>
    <button role="tab" data-tab="recent" aria-selected="false"></button>
  </div>

  <div class="kinds" role="group">
    <button data-kind="all"></button>
    <button data-kind="release"></button>
    <button data-kind="research"></button>
    <button data-kind="guide"></button>
  </div>

  <ol id="list"></ol>

  <footer id="footer"></footer>
</div>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script>
const DATA = __DATA__;
const T = {
  en: {
    title: "AI/ML News", daily: "Today", weekly: "This week", recent: "All",
    updated: "Updated", sumOn: "Show summaries", sumOff: "Hide summaries", discuss: "discussion",
    share: "Share", copied: "Link copied", isNew: "NEW",
    empty: "No news yet.", emptyKind: "Nothing in this category yet.",
    archive: "Archive", translated: "", translating: "",
    all: "All", release: "New releases", research: "Research", guide: "Guides", kindsLabel: "Category",
    dark: "Night mode", light: "Day mode",
    min: n => n === 1 ? "1 minute ago" : n + " minutes ago",
    hour: n => n === 1 ? "1 hour ago" : n + " hours ago",
    day: n => n === 1 ? "yesterday" : n + " days ago",
  },
  uz: {
    title: "AI/ML yangiliklar", daily: "Bugun", weekly: "Shu hafta", recent: "Barchasi",
    updated: "Yangilandi", sumOn: "Xulosalarni ko'rsatish", sumOff: "Xulosalarni yashirish", discuss: "muhokama",
    share: "Ulashish", copied: "Havola nusxalandi", isNew: "YANGI",
    empty: "Hozircha yangilik yo'q.", emptyKind: "Bu turda hozircha yangilik yo'q.",
    archive: "Arxiv", translated: "Google Translate orqali tarjima qilingan",
    translating: "Tarjima qilinmoqda…",
    all: "Hammasi", release: "Yangi relizlar", research: "Tadqiqotlar", guide: "Qo'llanmalar", kindsLabel: "Turi",
    dark: "Tungi rejim", light: "Kunduzgi rejim",
    min: n => n + " daqiqa oldin",
    hour: n => n + " soat oldin",
    day: n => n === 1 ? "kecha" : n + " kun oldin",
  },
};

// --- Saqlangan sozlamalar (faqat shu brauzerda) ---
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch {} },
};

// Til: ?lang=..., keyin saqlangan tanlov, keyin brauzer tili (o'zbek yoki rus bo'lsa — o'zbekcha)
function detectLang() {
  const q = new URLSearchParams(location.search).get("lang");
  if (T[q]) return q;
  let saved = null;
  try { saved = localStorage.getItem("lang"); } catch {}
  if (T[saved]) return saved;
  const langs = navigator.languages || [navigator.language || ""];
  return langs.some(l => /^(uz|ru)\b/i.test(l)) ? "uz" : "en";
}
let lang = detectLang();
let tab = "daily", kind = "all";
let showSum = store.get("sum", true);  // har bir yangilik ostidagi qisqa xulosa
const list = document.getElementById("list");

// "Yangi" belgisi: oldingi tashrifdan keyin topilgan yangiliklar. Birinchi tashrifda belgi yo'q.
const lastVisit = store.get("lastVisit", null);
const isNew = it => lastVisit !== null && it.first_seen > lastVisit;
store.set("lastVisit", Math.floor(Date.now() / 1000));

// O'qilganlar: sarlavhasi bosilgan yangiliklar (oxirgi 500 tasi)
let read = new Set(store.get("read", []));
function markRead(id) {
  if (read.has(id)) return;
  read.add(id);
  store.set("read", [...read].slice(-500));
}

function ago(ts) {
  const t = T[lang];
  const m = Math.max(1, Math.round((Date.now() / 1000 - ts) / 60));
  if (m < 60) return t.min(m);
  const h = Math.round(m / 60);
  if (h < 24) return t.hour(h);
  return t.day(Math.round(h / 24));
}
function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
const pick = (it, f) => (lang === "uz" && (it[f + "_uz"] || cache[it[f]])) || it[f];
// Qisqa xulosa: maqolaning asosiy gaplari, ular bo'lmasa — qisqa tavsif
function points(it) {
  const en = it.points || [];
  if (!en.length) { const s = pick(it, "summary"); return s ? [s] : []; }
  if (lang !== "uz") return en;
  const uz = it.points_uz || [];
  return en.map((p, i) => uz[i] || cache[p] || p);
}

// --- Brauzerda tarjima: server tarjima qila olmagan matnlar uchun (Google Translate) ---
const KEEP = /\b(Gemini|Gemma|Claude(?: Code)?|ChatGPT|Codex|OpenAI|Anthropic|DeepMind|Llama|Mistral|Qwen|DeepSeek|Grok|Copilot|Cursor|Sora|Veo|Imagen|Midjourney|Perplexity|Phi|Whisper|Stable Diffusion|Hugging Face|NVIDIA|Siri|Alexa|Apple Intelligence|Thinking Machines|Transformers|PyTorch|TensorFlow|JAX|Hacker News|Show HN|Ask HN|Astra|Agent Mode|Notebook ?LM|AI Studio|Vertex AI|Bedrock|Azure)\b/g;
let cache = store.get("tr_uz", {});
let translating = false;

async function gtranslate(text) {
  const names = [];
  const hidden = text.replace(KEEP, m => "ZXQ" + (names.push(m) - 1))
                     .replace(/\b[\w.-]+\/[\w.-]+\b/g, m => "ZXQ" + (names.push(m) - 1));
  const url = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=uz&dt=t&q=" + encodeURIComponent(hidden);
  const res = await (await fetch(url)).json();
  return res[0].map(s => s[0] || "").join("").trim().replace(/ZXQ(\d+)/g, (m, i) => names[+i] ?? m);
}

async function translateMissing() {
  const todo = new Set();
  for (const it of Object.values(DATA.items)) {
    if (!it.title_uz && !cache[it.title]) todo.add(it.title);
    if (it.summary && !it.summary_uz && !cache[it.summary]) todo.add(it.summary);
    const pts = it.points || [];
    if (pts.length && !(it.points_uz || []).length && pts.some(p => !cache[p])) todo.add(pts);  // bitta so'rovda
  }
  if (!todo.size) return;
  translating = true; render();
  const queue = [...todo];
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  let n = 0;
  const worker = async () => {
    while (queue.length) {
      const text = queue.shift();
      for (let attempt = 0; attempt < 3; attempt++) {  // Google cheklasa, biroz kutib qayta urinamiz
        try {
          if (Array.isArray(text)) {
            const out = (await gtranslate(text.join("\n"))).split("\n").map(s => s.trim()).filter(Boolean);
            if (out.length === text.length) text.forEach((p, i) => cache[p] = out[i]);
            else for (const p of text) cache[p] = await gtranslate(p);
          } else cache[text] = await gtranslate(text);
          break;
        } catch { await sleep(800 * (attempt + 1)); }
      }
      if (++n % 10 === 0) renderList();  // tarjima qilinganlarini darhol ko'rsatamiz
    }
  };
  await Promise.all(Array.from({length: 3}, worker));
  const keep = new Set(Object.values(DATA.items).flatMap(it => [it.title, it.summary, ...(it.points || [])]));
  cache = Object.fromEntries(Object.entries(cache).filter(([k]) => keep.has(k)));  // eski tarjimalarni tozalaymiz
  store.set("tr_uz", cache);
  translating = false; render();
}

function renderList() {
  const t = T[lang], items = DATA.lists[tab][kind].map(id => DATA.items[id]);
  if (!items.length) { list.innerHTML = `<p class="empty">${kind === "all" ? t.empty : t.emptyKind}</p>`; return; }
  list.innerHTML = items.map((it, i) => {
    const pts = showSum ? points(it) : [];
    const stars = it.sources[0] === "GitHub" && it.pop_label ? ` · ${esc(it.pop_label)}` : "";
    const discuss = it.discuss ? ` · <a href="${esc(it.discuss)}" target="_blank" rel="noopener">${t.discuss}</a>` : "";
    return `
    <li class="${read.has(it.id) ? "read" : ""}">
      <span class="num">${i + 1}</span>
      <div>
        ${isNew(it) && !read.has(it.id) ? `<span class="new">${t.isNew}</span>` : ""}<a class="title" data-id="${esc(it.id)}"
          href="${esc(it.url)}" target="_blank" rel="noopener">${esc(pick(it, "title"))}</a>
        <div class="meta">${esc(it.sources[0])} · ${ago(it.published)}${stars}${discuss}
          · <button class="link plain" data-act="share" data-id="${esc(it.id)}">${t.share}</button></div>
        ${pts.length ? `<ul class="pts${pts.length === 1 ? " one" : ""}">${pts.map(p => `<li>${esc(p)}</li>`).join("")}</ul>` : ""}
      </div>
    </li>`;
  }).join("");
}

const ICONS = {
  lines: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
  moon: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"/></svg>',
  sun: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>',
};
const isDark = () => document.documentElement.dataset.theme === "dark";

function render() {
  const t = T[lang];
  document.documentElement.lang = lang;
  document.title = t.title;
  document.getElementById("h1").textContent = t.title;
  document.getElementById("updated").textContent = translating ? t.translating : t.updated + " " + ago(DATA.updated);
  document.querySelectorAll(".lang button").forEach(b => b.setAttribute("aria-pressed", b.dataset.lang === lang));
  const th = document.getElementById("theme");
  th.innerHTML = isDark() ? ICONS.sun : ICONS.moon;
  th.title = th.ariaLabel = isDark() ? t.light : t.dark;
  const sb = document.getElementById("sumbtn");
  sb.innerHTML = ICONS.lines;
  sb.setAttribute("aria-pressed", showSum);
  sb.title = sb.ariaLabel = showSum ? t.sumOff : t.sumOn;
  document.querySelectorAll(".tabs button").forEach(b => {
    b.textContent = t[b.dataset.tab];
    b.setAttribute("aria-selected", b.dataset.tab === tab);
  });
  document.querySelector(".kinds").setAttribute("aria-label", t.kindsLabel);
  document.querySelectorAll(".kinds button").forEach(b => {
    b.textContent = t[b.dataset.kind];
    b.setAttribute("aria-pressed", b.dataset.kind === kind);
  });
  const parts = [];
  if (DATA.repo) parts.push(`<a href="${esc(DATA.repo)}/tree/main/hisobotlar" target="_blank" rel="noopener">${t.archive}</a>`);
  if (t.translated) parts.push(`<span>${t.translated}</span>`);
  document.getElementById("footer").innerHTML = parts.join("");
  renderList();
}

let toastTimer;
function toast(text) {
  const el = document.getElementById("toast");
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 1800);
}

async function share(it) {
  const title = pick(it, "title");
  if (navigator.share) {  // telefonda: tizimning ulashish oynasi (Telegram va boshqalar)
    try { await navigator.share({ title, url: it.url }); } catch {}
    return;
  }
  try { await navigator.clipboard.writeText(it.url); }
  catch {
    const ta = Object.assign(document.createElement("textarea"), { value: it.url });
    document.body.append(ta); ta.select(); document.execCommand("copy"); ta.remove();
  }
  toast(T[lang].copied);
}

document.querySelectorAll(".lang button").forEach(b => b.onclick = () => {
  lang = b.dataset.lang;
  try { localStorage.setItem("lang", lang); } catch {}
  render();
  if (lang === "uz") translateMissing();
});
document.getElementById("theme").onclick = () => {
  if (isDark()) delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = "dark";
  try { localStorage.setItem("theme", isDark() ? "dark" : "light"); } catch {}
  render();
};
document.getElementById("sumbtn").onclick = () => { showSum = !showSum; store.set("sum", showSum); render(); };
document.querySelectorAll(".tabs button").forEach(b => b.onclick = () => { tab = b.dataset.tab; render(); });
document.querySelectorAll(".kinds button").forEach(b => b.onclick = () => { kind = b.dataset.kind; render(); });
if (DATA.telegram) {
  const tg = document.getElementById("tg");
  tg.href = "https://t.me/" + DATA.telegram.slice(1);
  tg.hidden = false;
}
list.addEventListener("click", e => {
  const title = e.target.closest(".title");
  if (title) {  // havola yangi tabda ochiladi, ro'yxatda esa o'qilgan deb belgilanadi
    markRead(title.dataset.id);
    setTimeout(renderList, 0);
    return;
  }
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const it = DATA.items[b.dataset.id];
  if (b.dataset.act === "share") share(it);
});
render();
if (lang === "uz") translateMissing();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
