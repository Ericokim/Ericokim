#!/usr/bin/env python3
"""Render the README and self-contained profile SVGs. See profile/BUILD.md."""
import base64
import io
import json
import math
import os
import random
import re
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / "profile.json").read_text())
ICONS = json.loads((ROOT / "icons.json").read_text())
USER = CONFIG["username"]
TODAY = date.fromisoformat(os.environ["PROFILE_DATE"]) if "PROFILE_DATE" in os.environ else datetime.now(timezone.utc).date()
STATIC = os.environ.get("STATIC") == "1"
OFFLINE = os.environ.get("OFFLINE") == "1"
OUT = Path(os.environ.get("PROFILE_OUT", ROOT / "cards"))
INK, BORDER, TEXT, MUTED = "#0F1012", "#26292E", "#F3EEE6", "#A29C94"
ORANGE, BUTTER, SAGE, BLUSH = "#FF8A3D", "#FFD45C", "#8FD694", "#FF9EB1"
ACCENTS = (ORANGE, BLUSH, SAGE, BUTTER)
HEAT = ("#1C1E22", "#2E4429", "#4C7A38", SAGE, BUTTER, ORANGE)
TAU = math.tau
GLYPHS = {
    "pin": "M12 22s7-7 7-13a7 7 0 1 0-14 0c0 6 7 13 7 13z M12 7a2 2 0 1 0 0 4 2 2 0 0 0 0-4",
    "school": "M2 9l10-5 10 5-10 5z M6 11v6c3 3 9 3 12 0v-6 M22 9v7",
    "signal": "M3 19h18 M5 15l5-6 4 3 5-8 M15 4h4v4",
    "pair-extraordinaire": "M3 19v-2a4 4 0 0 1 4-4h2a4 4 0 0 1 4 4v2 M16 13h1a4 4 0 0 1 4 4v2 M8 5a3 3 0 1 0 0 6 3 3 0 0 0 0-6z M16 5a3 3 0 0 1 0 6",
    "pull-shark": "M2 16c4-1 7-3 9-9l3-4 2 8 5 4-4 2h-5l-3 3-1-3z M16 13h.1",
    "quickdraw": "M13 2L4 14h7l-1 8 10-12h-8z",
    "yolo": "M3 12h4l3-7 4 14 3-7h4 M3 4l2 2 M21 4l-2 2",
    "arctic-code-vault-contributor": "M12 2v20 M3 7l18 10 M3 17L21 7 M9 4l3 3 3-3 M9 20l3-3 3 3",
    "star": "M12 2l3 6 7 1-5 5 1 7-6-3-6 3 1-7-5-5 7-1z",
}
STACK = (
    ("Frontend", ORANGE, "react nextdotjs typescript javascript tailwindcss vite radixui shadcnui reacthookform zod framer figma"),
    ("Backend & Data", SAGE, "nodedotjs express mongodb postgresql supabase firebase python fastapi redis graphql swagger prisma"),
    ("Platform & Tooling", BUTTER, "docker github githubactions git vercel netlify linux npm vitest playwright eslint arduino"),
)
PLATFORMS = ("leetcode", "codechef", "geeksforgeeks", "hackerrank")
PLATFORM_URLS = dict(zip(PLATFORMS, ("https://leetcode.com/", "https://www.codechef.com/", "https://www.geeksforgeeks.org/", "https://www.hackerrank.com/")))


def get(url, payload=None):
    headers = {"User-Agent": "Ericokim-profile-renderer/1.0"}
    if payload is not None:
        headers.update(Authorization=f'Bearer {os.environ["GITHUB_TOKEN"]}', **{"Content-Type": "application/json"})
    request = Request(url, data=None if payload is None else json.dumps(payload).encode(), headers=headers)
    with urlopen(request, timeout=15) as response:
        data = response.read(12_000_001)
    if len(data) > 12_000_000:
        raise ValueError("Response exceeded 12 MB")
    return data


def graphql(query, **variables):
    response = json.loads(get("https://api.github.com/graphql", {"query": query, "variables": variables}))
    if response.get("errors"):
        raise ValueError("; ".join(error["message"] for error in response["errors"]))
    return response["data"]


COLLECTION = """
  totalCommitContributions totalPullRequestContributions totalIssueContributions
  contributionCalendar { totalContributions weeks { contributionDays { date contributionCount } } }
"""
PROFILE_QUERY = """
query($login:String!, $from:DateTime!, $to:DateTime!, $cursor:String) {
  user(login:$login) {
    createdAt followers { totalCount }
    repositoriesContributedTo(first:1, includeUserRepositories:false, privacy:PUBLIC) { totalCount }
    contributionsCollection(from:$from,to:$to) { """ + COLLECTION + """ }
    repositories(first:100, after:$cursor, ownerAffiliations:[OWNER], privacy:PUBLIC) {
      totalCount pageInfo { hasNextPage endCursor }
      nodes { id isFork stargazerCount languages(first:20, orderBy:{field:SIZE,direction:DESC}) {
        pageInfo { hasNextPage endCursor } edges { size node { name } }
      } }
    }
  }
}
"""
REPO_QUERY = """
query($id:ID!, $cursor:String!) {
  node(id:$id) { ... on Repository {
    languages(first:100, after:$cursor, orderBy:{field:SIZE,direction:DESC}) {
      pageInfo { hasNextPage endCursor } edges { size node { name } }
    }
  } }
}
"""
REPOSITORIES_QUERY = """
query($login:String!, $cursor:String) {
  user(login:$login) {
    repositories(first:100, after:$cursor, ownerAffiliations:[OWNER], privacy:PUBLIC) {
      nodes { id isFork stargazerCount languages(first:20, orderBy:{field:SIZE,direction:DESC}) {
        pageInfo { hasNextPage endCursor } edges { size node { name } }
      } }
      pageInfo { hasNextPage endCursor }
    }
  }
}
"""


def live_data():
    start = TODAY - timedelta(days=364)
    created_end = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    user = graphql(PROFILE_QUERY, login=USER, cursor=None, **{
        "from": f"{start}T00:00:00Z", "to": min(f"{TODAY}T23:59:59Z", created_end[:19] + "Z"),
    })["user"]
    connection = user["repositories"]
    repositories = connection["totalCount"]
    stars = 0
    languages = Counter()
    while True:
        for repo in connection["nodes"]:
            stars += repo["stargazerCount"]
            if repo["isFork"]:
                continue
            language_page = repo["languages"]
            while True:
                languages.update({edge["node"]["name"]: edge["size"] for edge in language_page["edges"]})
                if not language_page["pageInfo"]["hasNextPage"]:
                    break
                language_page = graphql(REPO_QUERY, id=repo["id"], cursor=language_page["pageInfo"]["endCursor"])["node"]["languages"]
        if not connection["pageInfo"]["hasNextPage"]:
            break
        connection = graphql(REPOSITORIES_QUERY, login=USER, cursor=connection["pageInfo"]["endCursor"])["user"]["repositories"]
    collection = user["contributionsCollection"]
    calendar = {date.fromisoformat(day["date"]): day["contributionCount"]
                for week in collection["contributionCalendar"]["weeks"] for day in week["contributionDays"]}
    created = date.fromisoformat(user["createdAt"][:10])
    years = TODAY.year - created.year - ((TODAY.month, TODAY.day) < (created.month, created.day))
    return {
        "source": "GitHub GraphQL", "calendar_source": "GitHub GraphQL", "calendar_end": TODAY,
        "days": calendar, "languages": languages,
        "commits": collection["totalCommitContributions"], "prs": collection["totalPullRequestContributions"],
        "issues": collection["totalIssueContributions"], "stars": stars, "followers": user["followers"]["totalCount"],
        "repos": repositories, "contributed": user["repositoriesContributedTo"]["totalCount"], "years": years,
        "total": collection["contributionCalendar"]["totalContributions"],
    }


def sample_data():
    rng = random.Random(117)
    calendar = {}
    for offset in range(364, -1, -1):
        day = TODAY - timedelta(days=offset)
        chance = 0.28 if day.weekday() >= 5 else 0.77
        calendar[day] = min(18, round(rng.expovariate(0.28)) + 1) if rng.random() < chance else 0
    source = "Sample GitHub data"
    calendar_source = source
    calendar_end = TODAY
    snapshot = ROOT / "calendar-snapshot.json"
    if snapshot.exists():
        public_days = {date.fromisoformat(day): count for day, count in json.loads(snapshot.read_text()).items()}
        if public_days:
            through = min(TODAY, max(public_days))
            dates = [through-timedelta(days=offset) for offset in range(364,-1,-1)]
            if all(day in public_days for day in dates):
                calendar = {day: public_days[day] for day in dates}
                calendar_end = through
                calendar_source = f'Public GitHub snapshot · {through.strftime("%b %d, %Y").replace(" 0"," ")}'
    return {
        "source": source, "calendar_source": calendar_source, "calendar_end": calendar_end, "days": calendar,
        "languages": Counter({"TypeScript": 512, "JavaScript": 270, "CSS": 112, "Python": 91, "HTML": 61, "Shell": 21, "Dockerfile": 14}),
        "commits": 641, "prs": 92, "issues": 37, "stars": 24, "followers": 8,
        "repos": 64, "contributed": 41, "years": 8, "total": sum(calendar.values()),
    }


class AchievementParser(HTMLParser):
    """Read the badge link, image alt and optional tier from public profile HTML."""

    def __init__(self):
        super().__init__()
        self.badges = {}
        self.slug = None
        self.title = None
        self.tier = 1

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            self.slug = parse_qs(urlsplit(attrs.get("href", "")).query).get("achievement", [None])[0]
            self.title = None
            self.tier = 1
        if tag == "img" and self.slug and attrs.get("alt", "").startswith("Achievement: "):
            self.title = attrs["alt"].removeprefix("Achievement: ").strip()

    def handle_data(self, data):
        match = re.fullmatch(r"[x×](\d+)", data.strip())
        if self.slug and self.title and match:
            self.tier = int(match[1])

    def handle_endtag(self, tag):
        if tag == "a" and self.slug:
            if self.title:
                self.badges[self.slug] = (self.title, self.tier)
            self.slug = None


def fetch_achievements():
    if not OFFLINE:
        try:
            parser = AchievementParser()
            parser.feed(get(f"https://github.com/{USER}?tab=achievements").decode())
            if parser.badges:
                return parser.badges, "GitHub achievement tiers"
            raise ValueError("No recognizable achievement badges")
        except (ValueError, OSError) as error:
            print(f"Achievements unavailable: {error}", file=sys.stderr)
    snapshot = ROOT / "achievements.json"
    if snapshot.exists():
        return json.loads(snapshot.read_text()), "Public GitHub snapshot"
    return {"pull-shark": ("Pull Shark", 2), "quickdraw": ("Quickdraw", 1)}, "Sample achievements"


def load_avatar():
    url = f'https://avatars.githubusercontent.com/u/{CONFIG["avatar_id"]}?s=384'
    if not OFFLINE:
        try:
            return ImageOps.fit(Image.open(io.BytesIO(get(url))).convert("RGB"), (384, 384)), False
        except (OSError, ValueError) as error:
            print(f"Avatar unavailable: {error}", file=sys.stderr)
    fallback = ROOT / "avatar-fallback.jpg"
    if fallback.exists():
        return ImageOps.fit(Image.open(fallback).convert("RGB"), (384, 384)), False
    return Image.new("RGB", (384, 384), "#703E2E"), True


@lru_cache(maxsize=None)
def metrics(weight):
    slug = "fragment-mono" if weight == 400 else "bricolage-grotesque"
    return TTFont(ROOT / "fonts" / f"{slug}-latin-{weight}-normal.woff", recalcTimestamp=False)


def width(value, size, weight=500):
    font = metrics(weight)
    cmap = font.getBestCmap()
    advances = font["hmtx"].metrics
    return size * sum(advances[cmap.get(ord(char), ".notdef")][0] for char in value) / font["head"].unitsPerEm


def num(value):
    return f"{value:,.0f}"


def f(value):
    return f"{value:.4f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def attributes(**items):
    return "".join(f' {key.replace("_", "-").rstrip("-")}="{escape(f(value), quote=True)}"'
                   for key, value in items.items() if value is not None)


def rect(x, y, w, h, fill, radius=0, **extra):
    return f'<rect{attributes(x=x, y=y, width=w, height=h, rx=radius, fill=fill, **extra)}/>'


def circle(x, y, radius, fill, **extra):
    return f'<circle{attributes(cx=x, cy=y, r=radius, fill=fill, **extra)}/>'


def path(d, fill="none", **extra):
    return f'<path{attributes(d=d, fill=fill, **extra)}/>'


def line(x1, y1, x2, y2, stroke, sw=1, **extra):
    return f'<line{attributes(x1=x1, y1=y1, x2=x2, y2=y2, stroke=stroke, stroke_width=sw, **extra)}/>'


def poly(points, color, **extra):
    return '<polygon' + attributes(points=" ".join(f"{f(x)},{f(y)}" for x, y in points), fill=color, **extra) + '/>'


def group(content, **extra):
    return f'<g{attributes(**extra)}>{content}</g>'


def translate(content, x, y, **extra):
    return group(content, transform=f"translate({f(x)} {f(y)})", **extra)


def linear(name, stops, direction=(0, 0, 100, 0)):
    x1, y1, x2, y2 = (f"{v}%" for v in direction)
    tags = "".join(f'<stop offset="{offset}%" stop-color="{color}" stop-opacity="{opacity}"/>'
                   for offset, color, opacity in stops)
    return f'<linearGradient{id_attr(name)} x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">{tags}</linearGradient>'


def id_attr(name):
    return attributes(id=name)


def paint(name):
    return f"url(#{name})"


def darken(hex_color, ratio):
    return "#" + "".join(f"{round(int(hex_color[i:i+2], 16) * ratio):02x}" for i in (1, 3, 5))


def mix(a, b, ratio):
    return "#" + "".join(f"{round(int(a[i:i+2],16)*(1-ratio)+int(b[i:i+2],16)*ratio):02x}" for i in (1,3,5))


def logo(key, x, y, size, fill=None, **extra):
    item = ICONS[key]
    color = item["color"]
    channels = [int(color[i:i+2], 16) for i in (1, 3, 5)]
    if sum(value * ratio for value, ratio in zip(channels, (.213, .715, .072))) > 150:
        color = darken(color, .63)
    transform = f"translate({f(x)} {f(y)}) scale({f(size / 24)})"
    return path(item["path"], fill or color, transform=transform, **extra)


def glyph(key, x, y, size, color):
    return path(GLYPHS.get(key, GLYPHS["star"]), stroke=color, stroke_width=1.55,
                stroke_linecap="round", stroke_linejoin="round",
                transform=f"translate({f(x)} {f(y)}) scale({f(size / 24)})")


def heat(count):
    return HEAT[0 if not count else 1 if count < 3 else 2 if count < 6 else 3 if count < 10 else 4 if count < 15 else 5]


def timing(name, length, delay=0, ease="ease-in-out"):
    return "" if STATIC else f"animation:{name} {length}s {ease} {delay}s infinite"


def frames(name, content):
    return f"@keyframes {name}{{{content}}}"


def image_uri(image):
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=89, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


class Card:
    def __init__(self, filename, title, height, wide=1280, background=INK):
        self.filename, self.title = filename, title
        self.wide, self.height, self.background = wide, height, background
        self.parts, self.rules, self.defs = [], [], []

    def text(self, value, x, y, size=24, weight=500, color=TEXT, anchor="start", **extra):
        value = str(value)
        return f'<text{attributes(x=x, y=y, fill=color, class_=f"f{weight}", font_size=size, text_anchor=anchor, **extra)}>{escape(value)}</text>'

    def put(self, *parts):
        self.parts.extend(parts)

    def head(self, title, caption=None):
        self.put(rect(43, 32, 24, 4, ORANGE, 2), self.text(title, 42, 83, 43, 800))
        if caption:
            self.put(self.text(caption, self.wide - 43, 48, 14, 400, MUTED, "end"))

    def pill(self, value, x, y, bg, color=INK, size=14, pad=13, h=25):
        w = width(value, size, 400) + 2 * pad
        return rect(x, y, w, h, bg, h/2) + self.text(value, x+w/2, y+h/2+size*.34, size, 400, color, "middle")

    def add_motion(self, animated, still):
        self.put(still if STATIC else group(animated, class_="motion") + group(still, class_="still"))

    def write(self):
        font_rules = []
        characters = {}
        for element in ElementTree.fromstring(f'<g>{"".join(self.parts)}</g>').iter("text"):
            weight = int(element.attrib["class"][1:])
            characters.setdefault(weight, set()).update(element.text or "")
        for weight, chars in sorted(characters.items()):
            family = f"Card{weight}"
            source = metrics(weight)
            missing = chars - {chr(code) for code in source.getBestCmap()}
            if missing:
                raise ValueError(f"{self.filename}: font {weight} lacks {sorted(missing)!r}")
            options = subset.Options()
            options.recalc_timestamp = False
            options.layout_features = []
            options.bidi_closure = False
            source = TTFont(source.reader.file.name, recalcTimestamp=False)
            sub = subset.Subsetter(options=options)
            sub.populate(text="".join(sorted(chars)))
            sub.subset(source)
            source.flavor = "woff"
            output = io.BytesIO()
            source.save(output)
            encoded = base64.b64encode(output.getvalue()).decode()
            font_rules.append(f"@font-face{{font-family:{family};src:url(data:font/woff;base64,{encoded}) format('woff');font-weight:{weight}}}.f{weight}{{font-family:{family},{'monospace' if weight==400 else 'sans-serif'};font-weight:{weight}}}")
        css = "text{font-kerning:none;font-variant-ligatures:none;white-space:pre}.still{display:none}"
        css += "".join(font_rules + ([] if STATIC else self.rules))
        css += "@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}.motion{display:none!important}.still{display:inline!important}}"
        body = [rect(.5, .5, self.wide-1, self.height-1, self.background, 18, stroke=BORDER)]
        body += self.parts
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.wide}" height="{self.height}" viewBox="0 0 {self.wide} {self.height}" role="img" aria-labelledby="title">'
               f'<title id="title">{escape(self.title)}</title><style>{css}</style><defs>{"".join(self.defs)}</defs>{"".join(body)}</svg>\n')
        write_if_changed(OUT / f"{self.filename}.svg", svg)


def write_if_changed(file, contents):
    encoded = contents.encode()
    if not file.exists() or file.read_bytes() != encoded:
        temporary = file.with_suffix(f"{file.suffix}.tmp")
        temporary.write_bytes(encoded)
        temporary.replace(file)


def shadow(x, y, rx, ry, opacity=.25):
    return f'<ellipse{attributes(cx=x, cy=y, rx=rx, ry=ry, fill="#000", opacity=opacity)}/>'


def count_label(card, value, label, x, y, color=TEXT):
    card.put(card.text(num(value), x, y, 34, 800, color),
             card.text(label, x, y+25, 13, 400, MUTED))


def type_line(card, value, x, y, size, seconds, css_name, delay=0, extra=""):
    length = width(value, size, 400)
    cls = f"{css_name}Clip"
    card.defs.append(f'<clipPath id="{cls}">{rect(0,-size,length+11,size*1.6,"white",class_=f"reveal {cls}")}</clipPath>')
    clip = f"clip-path:url(#{cls})"
    card.rules.append(frames(css_name, f"0%,6%{{width:0px}}47%,82%{{width:{length+11:.2f}px}}98%,100%{{width:0px}}"))
    card.rules.append(frames(f"{css_name}Cursor", f"0%,6%{{transform:translateX(0)}}47%,100%{{transform:translateX({length+3:.2f}px)}}"))
    queue = f".{cls}.reveal{{{timing(css_name, seconds, delay, f'steps({len(value)})')}}}"
    card.rules.append(queue)
    text = card.text(value, 0, 0, size, 400)
    cursor_style = timing(f"{css_name}Cursor", seconds, delay, f"steps({len(value)})")
    if not STATIC:
        cursor_style += ",cursorBlink .82s steps(1) infinite"
    if not any(rule.startswith("@keyframes cursorBlink") for rule in card.rules):
        card.rules.append(frames("cursorBlink","50%{fill-opacity:.16}"))
    cursor = rect(0, -(size*.83), 9, size, ORANGE, 1, style=cursor_style)
    animated = translate(group(text, style=clip) + cursor, x, y, **({"style": extra} if extra else {}))
    still = translate(text + rect(length+3, -(size*.83), 9, size, ORANGE, 1), x, y)
    return animated, still


def render_header(data, avatar, avatar_sample):
    source = data["source"]
    if data["calendar_source"] != source:
        source += " · " + data["calendar_source"]
    card = Card("01-header", f'{CONFIG["name"]}, full-stack software engineer. {source}.', 458)
    cx, cy = 260, 229
    card.defs.extend([
        linear("ring", [(0, ORANGE, 1), (49, BUTTER, 1), (100, SAGE, 1)], (0, 0, 100, 100)),
        linear("photoShine", [(0, "#FFF", 0), (48, "#FFF", .4), (100, "#FFF", 0)]),
        linear("panel", [(0, "#271B18", 1), (100, INK, 1)]),
        f'<clipPath id="photo">{circle(cx, cy, 100, "#FFF")}</clipPath>',
    ])
    card.put(rect(16, 16, 485, 426, paint("panel"), 13),
             line(510, 38, 510, 420, BORDER),
             circle(cx, cy, 166, "none", stroke="#5D5148", stroke_dasharray="3 7"))
    days = data["days"]
    for week in range(52):
        last = data["calendar_end"] - timedelta(days=(51-week)*7)
        n = sum(days.get(last-timedelta(days=d), 0) for d in range(7))
        theta = week * TAU / 52 - math.pi/2
        length = 5 + min(28, math.sqrt(n)*3.1)
        start = (cx + math.cos(theta)*113, cy + math.sin(theta)*113)
        end = (cx + math.cos(theta)*(113+length), cy + math.sin(theta)*(113+length))
        card.put(line(*start, *end, heat(round(n/3)), 4, stroke_linecap="round"))
    card.rules.extend([
        frames("rotate", "to{transform:rotate(360deg)}"),
        frames("counter", "to{transform:rotate(-360deg)}"),
        frames("assemble", "0%,91%,100%{opacity:0;transform:translate(var(--dx),var(--dy)) rotate(var(--r))}17%,74%{opacity:1;transform:translate(0,0) rotate(0)}42%,68%{opacity:0;transform:translate(0,0)}"),
        frames("portrait", "0%,20%,81%,100%{opacity:0}36%,72%{opacity:1}"),
        frames("photoScan", "0%,41%{opacity:0;transform:translateX(-110px)}47%{opacity:1}63%,100%{opacity:0;transform:translateX(255px)}"),
        frames("role", "0%,24%{visibility:visible}25%,100%{visibility:hidden}"),
    ])
    ring = circle(cx, cy, 104, "none", stroke=paint("ring"), stroke_width=3, style=f"transform-origin:{cx}px {cy}px;{timing('rotate',14,ease='linear')}")
    card.put(ring)
    orbit = []
    for i, key in enumerate(("react", "typescript", "nodedotjs", "postgresql", "docker", "git", "python", "tailwindcss")):
        theta = TAU*i/8
        x, y = cx+166*math.cos(theta), cy+166*math.sin(theta)
        element = circle(x, y, 21, "#EDE6D9", stroke="#74675B") + logo(key, x-11, y-11, 22)
        orbit.append(group(element, style=f"transform-origin:{f(x)}px {f(y)}px;{timing('counter',38,ease='linear')}"))
    card.put(group("".join(orbit), style=f"transform-origin:{cx}px {cy}px;{timing('rotate',38,ease='linear')}"))
    mosaic = avatar.resize((24, 24), Image.Resampling.BOX)
    rng = random.Random(972)
    tiles = []
    for y in range(24):
        for x in range(24):
            if math.hypot(x-11.5, y-11.5) > 12:
                continue
            color = "#%02x%02x%02x" % mosaic.getpixel((x, y))
            px, py = cx-100+x*200/24, cy-100+y*200/24
            tiles.append(rect(px, py, 8.5, 8.5, color, .7, style=(
                f"transform-box:fill-box;transform-origin:center;--dx:{rng.randint(-90,90)}px;--dy:{rng.randint(-75,75)}px;"
                f"--r:{rng.randint(-130,130)}deg;{timing('assemble',14,-rng.random()*.75)}")))
    portrait = f'<image{attributes(x=cx-100,y=cy-100,width=200,height=200,href=image_uri(avatar))}/>'
    if avatar_sample:
        portrait += card.text("EM", cx, cy+23, 64, 800, TEXT, "middle")
    sweep = rect(cx-112, cy-100, 58, 200, paint("photoShine"), style=timing("photoScan",14))
    card.add_motion(group("".join(tiles), clip_path=paint("photo")) +
                    group(group(portrait, style=timing("portrait",14))+sweep, clip_path=paint("photo")),
                    group(portrait, clip_path=paint("photo")))
    card.put(circle(cx+76, cy+73, 12, INK), circle(cx+76, cy+73, 7, SAGE))
    card.put(card.text("52-WEEK ACTIVITY", cx, 434, 12, 400, MUTED, "middle"),
             card.text("~/github $ whoami", 556, 71, 18, 400, ORANGE),
             card.text(CONFIG["name"], 551, 146, 70, 800))
    if avatar_sample:
        card.put(card.text("Sample avatar", cx, 38, 12, 400, MUTED, "middle"))
    roles = CONFIG["roles"]
    animated = []
    for i, role in enumerate(roles):
        a, _ = type_line(card, role, 556, 193, 25, 4, f"type{i}")
        animated.append(group(a, style=timing("role", 16, i*4-16, "steps(1)")))
    _, still = type_line(card, roles[0], 556, 193, 25, 4, "primaryRole")
    card.add_motion("".join(animated), still)
    for i, (symbol, label) in enumerate(zip(("pin", "school", "signal"), (CONFIG["location"], CONFIG["college"], CONFIG["learning"]))):
        y = 242 + i*30
        card.put(glyph(symbol, 557, y-16, 18, (ORANGE,SAGE,BUTTER)[i]),
                 card.text(label, 588, y, 19))
    card.put(line(554, 330, 1232, 330, BORDER))
    for i, (key, label) in enumerate((("followers", "Followers"), ("stars", "Stars earned"), ("repos", "Public repos"), ("total", "Contributions / yr"))):
        count_label(card, data[key], label, 556+i*171, 378)
    card.put(card.text(source, 1232, 432, 13, 400, MUTED, "end"))
    card.write()


def render_about(avatar):
    card = Card("02-about", "About Eric, a conversation in eight messages", 609)
    card.defs.append('<clipPath id="mini">' + circle(69, 63, 25, "#fff") + '</clipPath>')
    card.put(rect(17,17,1246,90,"#17191C",13),
             group(f'<image{attributes(x=44,y=38,width=50,height=50,href=image_uri(avatar.resize((80,80))))}/>',clip_path=paint("mini")),
             circle(89, 82, 8, INK), circle(89, 82, 5, SAGE),
             card.text("About Eric", 113, 61, 28, 800),
             card.text("online · usually replies in a commit", 114, 85, 14, 400, SAGE))
    messages = (
        "What kind of work do you do?", "I build web apps, mobile apps, and the APIs behind them.",
        "Which tools do you reach for first?", "React, TypeScript, and Node.js. PostgreSQL when the data fits.",
        "What have you shipped?", "Licensing, revenue collection, surveys, and other business workflows.",
        "What are you learning now?", "Industrial IoT and applied AI, starting with how PLCs share data.",
    )
    card.rules.append(frames("typingDot", "50%{transform:translateY(-4px)}"))
    for i, message in enumerate(messages):
        answer = i % 2
        by = 128+i*58
        size = 23
        w = width(message, size, 500)+42
        bx = 1236-w if answer else 43
        bubble = rect(bx,by,w,43,ORANGE if answer else "#232528",14)
        bubble += card.text(message,bx+21,by+29,size,500,INK if answer else TEXT)
        dx = 1174 if answer else 43
        dots = rect(dx,by,62,43,"#232528",14)
        for dot in range(3):
            dots += circle(dx+17+14*dot, by+22, 3, MUTED, style=timing("typingDot",.63,dot*.1))
        show = 4+i*8.3
        hide = show+3.3
        card.rules.extend([
            frames(f"dots{i}", f"0%,{show-.05}%{{opacity:0}}{show}%,{hide-.05}%{{opacity:1}}{hide}%,100%{{opacity:0}}"),
            frames(f"bubble{i}", f"0%,{hide-.05}%{{opacity:0;transform:translateY(6px)}}{hide+2.2}%,94%{{opacity:1;transform:none}}100%{{opacity:0}}"),
        ])
        card.add_motion(group(dots, style=timing(f"dots{i}",22)) +
                        group(bubble, style=timing(f"bubble{i}",22)), bubble)
    card.write()


def animate_transform(kind, values, seconds):
    return f'<animateTransform{attributes(attributeName="transform", type=kind, values=";".join(values), dur=f"{seconds}s", repeatCount="indefinite")}/>'


def render_stack():
    card = Card("03-tech-stack", "Tech Stack. Thirty-six frontend, backend and platform tools.", 469)
    card.head("Tech Stack", "36 tools")
    card.defs.append("""<radialGradient id="ball" cx="31%" cy="23%" r="78%"><stop stop-color="#FFF"/><stop offset=".48" stop-color="#F4EBDD"/><stop offset=".82" stop-color="#D1C5B5"/><stop offset="1" stop-color="#B7AD9E"/></radialGradient>
<filter id="ballShadow" x="-60%" y="-60%" width="220%" height="240%"><feDropShadow dx="0" dy="6" stdDeviation="4" flood-opacity=".55"/></filter>""")
    for index, (title, color, entries) in enumerate(STACK):
        cx, cy = 241+index*399, 269
        rx, ry = 153, 57
        tilt = (-14, 11, -14)[index]
        card.put(rect(cx-183,110,366,326,"#141517",14,stroke=BORDER),
                 card.text(title,cx,147,18,400,color,"middle"))
        keys = entries.split()
        rot = math.radians(tilt)
        duration = 25 + index*3
        direction = -1 if index % 2 else 1

        def position(angle):
            x, y = rx*math.cos(angle), ry*math.sin(angle)
            return (x*math.cos(rot)-y*math.sin(rot), x*math.sin(rot)+y*math.cos(rot))

        def track(start, end, color_, sw):
            points = [position(math.radians(start+(end-start)*j/32)) for j in range(33)]
            return path("M"+" L".join(f"{f(x)} {f(y)}" for x,y in points), stroke=color_,stroke_width=sw)
        back = track(180,360,"#48433D",2)
        front = track(0,180,color,2)
        core = shadow(0, 92, 124, 19, .43)
        core += f'<ellipse{attributes(cx=0,cy=21,rx=90,ry=22,fill="#25272A",stroke="#36383B")}/>'
        core += rect(-89,-1,178,22,"#202225")
        core += f'<ellipse{attributes(cx=0,cy=-1,rx=89,ry=22,fill="#303236",stroke="#484746")}/>'
        ball_paths = {"front": [], "back": []}
        stills = {"front": [], "back": []}
        for j, key in enumerate(keys):
            angle0 = TAU*j/len(keys) + .14
            angles = [angle0 + direction*TAU*n/64 for n in range(65)]
            scales = [(.84+.21*math.sin(a)) for a in angles]
            coords = [position(a) for a in angles]
            ball = circle(0,0,27,paint("ball"),stroke="#B7AD9E",stroke_width=".75",filter=paint("ballShadow"))
            ball += f'<ellipse{attributes(cx=-8,cy=-16,rx=8,ry=3.4,fill="#FFF",opacity=.68)}/>'
            ball += logo(key,-13,-13,26)
            layer = "front" if math.sin(angle0) >= 0 else "back"
            stills[layer].append(translate(group(ball, transform=f"scale({f(scales[0])})"),*coords[0],
                                           opacity=.84+.15*math.sin(angle0)))
            for layer_name in ball_paths:
                if STATIC:
                    continue
                opacity = [f(.82+.18*math.sin(a)) if (math.sin(a)>=0)==(layer_name=="front") else "0" for a in angles]
                anim_opacity = f'<animate{attributes(attributeName="opacity",values=";".join(opacity),calcMode="discrete",dur=f"{duration}s",repeatCount="indefinite")}/>'
                scale_anim = animate_transform("scale",[f(s) for s in scales],duration)
                move_anim = animate_transform("translate",[f"{f(x)} {f(y)}" for x,y in coords],duration)
                ball_paths[layer_name].append(group(group(ball+scale_anim)+move_anim+anim_opacity,opacity=opacity[0]))
        # Depth is drawn in painter order. Rear balls pass behind the opaque hub.
        card.add_motion(translate(back+"".join(ball_paths["back"])+core+front+"".join(ball_paths["front"]),cx,cy),
                        translate(back+"".join(stills["back"])+core+front+"".join(stills["front"]),cx,cy))
        top_names = " · ".join(ICONS[key]["title"] for key in keys[:3])
        card.put(card.text(top_names,cx,407,15,400,MUTED,"middle"))
    card.write()


def rank_for(data):
    factors = (("commits", 1200), ("prs", 250), ("issues", 100), ("stars", 150),
               ("repos", 70), ("followers", 100), ("contributed", 50))
    score = sum(min(1, math.log1p(data[key])/math.log1p(limit)) for key, limit in factors) / len(factors)
    return next(rank for cutoff, rank in ((.90,"S"),(.77,"A+"),(.64,"A"),(.51,"A-"),(.38,"B+"),(0,"B")) if score >= cutoff)


def render_stats(data):
    card = Card("04-github-stats", f'GitHub Stats. {data["source"]}.', 430, 630)
    card.head("GitHub Stats", data["source"])
    card.rules.extend([
        frames("grow", "0%,7%{transform:scaleY(.02)}29%,97%{transform:scaleY(1)}100%{transform:scaleY(.02)}"),
        frames("valuePop", "0%,16%{opacity:0;transform:translateY(8px)}32%,96%{opacity:1;transform:none}100%{opacity:0}"),
        frames("coinFlip", "0%,66%,100%{transform:scaleX(1)}80%,90%{transform:scaleX(.12)}"),
    ])
    for i in range(4):
        y = 323+i*12
        card.put(path(f"M42 {y}H354l34 -22H76z", stroke="#25272B"))
    values = [("Commit","commits"),("PR","prs"),("Issue","issues"),("Star","stars"),("Repo","repos"),("Contrib.","contributed")]
    peak = max(1, max(data[key] for _,key in values))
    for i, (label,key) in enumerate(values):
        x, floor = 53+i*51, 330
        height = 8 + 151 * math.log1p(data[key]) / math.log1p(peak)
        color = (ORANGE,BUTTER,SAGE,BLUSH)[i%4]
        y = floor-height
        parts = rect(x,y,29,height,color) + poly([(x+29,y),(x+42,y-10),(x+42,floor-10),(x+29,floor)],darken(color,.53))
        parts += poly([(x,y),(x+13,y-10),(x+42,y-10),(x+29,y)],mix(color,"#FFFFFF",.38))
        card.put(group(parts,style=f"transform-origin:{x}px {floor}px;{timing('grow',9,i*.1)}"),
                 group(card.text(num(data[key]),x+20,y-20,14,400,TEXT,"middle"),style=timing("valuePop",9,i*.1)),
                 card.text(label,x+15,366,11,400,MUTED,"middle"))
    card.defs.append(linear("gold",[(0,"#725022",1),(15,"#CA9639",1),(38,"#FFE49B",1),(64,"#C4892D",1),(100,"#885114",1)]))
    cx, cy = 490, 229
    coin = circle(cx+9,cy,65,"#805019",stroke="#F6AB35",stroke_width=2)
    coin += circle(cx,cy,65,paint("gold"),stroke="#FFD45C",stroke_width=2)
    coin += circle(cx,cy,53,"#E7B75E",stroke="#95651F",stroke_width=2)
    coin += circle(cx,cy,46,"none",stroke="#6D4E26",stroke_dasharray="2 4")
    coin += card.text(rank_for(data),cx,cy+20,58,800,"#503018","middle")
    card.put(shadow(cx,308,67,10), group(coin,style=f"transform-origin:{cx}px {cy}px;{timing('coinFlip',6)}"),
             card.text("PROFILE RANK",cx,347,13,400,BUTTER,"middle"),
             card.text("Commits, PRs & issues · trailing 365 days",42,406,12,400,MUTED))
    card.write()


def render_languages(data):
    card = Card("05-languages", f'Most Used Languages by bytes. {data["source"]}.', 430, 630)
    card.head("Most Used Languages")
    card.put(card.text("By bytes · public, non-fork repositories",42,112,14,400,MUTED),
             card.text(data["source"],588,406,13,400,MUTED,"end"))
    colors = (ORANGE,SAGE,BUTTER,BLUSH,"#DDB89B","#76A783","#817D74")
    pairs = sorted(data["languages"].items(), key=lambda pair: (-pair[1],pair[0]))
    if len(pairs) > 7:
        pairs = pairs[:6] + [("Other",sum(value for _,value in pairs[6:]))]
    if not pairs:
        card.put(card.text("No language bytes available", 42, 220, 25, 700))
        card.write()
        return
    total = sum(value for _,value in pairs)
    cx,cy,rx,ry = 205,253,145,79
    card.put(shadow(cx,337,144,20))
    card.rules.extend([frames("sliceFall","0%,4%{opacity:0;transform:translateY(-27px)}22%,97%{opacity:1;transform:none}100%{opacity:0}"),
                       frames("sliceLead","0%,4%{opacity:0;transform:translateY(-27px)}22%,61%,90%,97%{opacity:1;transform:none}72%,81%{transform:translateY(-11px)}100%{opacity:0}")])
    start = math.pi*.12
    walls, roofs = [], []
    for i,(label,value) in enumerate(pairs):
        color = colors[i]
        portion = value/total
        end = start+TAU*portion
        n = max(2, math.ceil(portion*112))
        angles = [start+(end-start)*j/n for j in range(n+1)]
        def point(a, ratio, depth=0):
            return cx+rx*ratio*math.cos(a), cy+ry*ratio*math.sin(a)+depth
        outer = [point(a,1) for a in angles]
        inner = [point(a,.56) for a in reversed(angles)]
        shift = timing("sliceLead" if i==0 else "sliceFall",9,i*.13)
        visible = []
        for a,b in zip(angles,angles[1:]):
            front = math.sin((a+b)/2)>0
            ratio = 1 if front else .56
            visible.append(poly([point(a,ratio),point(b,ratio),point(b,ratio,23),point(a,ratio,23)],darken(color,.51 if front else .37)))
        walls.append(group("".join(visible),style=shift))
        roof = poly(outer+inner,color,stroke=INK if len(pairs)>1 else color,stroke_width=2,stroke_linejoin="round")
        roofs.append(group(roof,style=shift))
        y = 156+i*33
        label_size = min(16, 145*16/max(1,width(label,16,500)))
        card.put(rect(390,y-12,13,13,color,3),card.text(label,416,y,label_size),
                 card.text(f"{portion:.1%}",585,y,14,400,TEXT,"end"))
        start = end
    card.put(*walls,*roofs)
    card.write()


def streaks(calendar, through):
    runs = []
    for day in sorted(calendar):
        if calendar[day] < 1:
            continue
        if runs and day == runs[-1][1]+timedelta(days=1):
            runs[-1] = (runs[-1][0], day)
        else:
            runs.append((day,day))
    def length(run):
        return (run[1]-run[0]).days+1
    current = runs[-1] if runs and runs[-1][1] >= through-timedelta(days=1) else None
    longest = max(runs,key=length,default=None)
    return tuple((length(run), run) if run else (0,None) for run in (current,longest))


def date_range(run):
    if not run:
        return "No active date range"
    return " – ".join(day.strftime("%b %d, %Y").replace(" 0"," ") for day in run)


def render_streak(data):
    card = Card("06-streak", f'Contribution streaks. {data["calendar_source"]}.', 335)
    card.head("Contribution Streak", data["calendar_source"])
    through = data["calendar_end"]
    (current,current_range),(longest,long_range) = streaks(data["days"], through)
    card.defs.append(linear("fire",[(0,BUTTER,1),(56,ORANGE,1),(100,"#D95232",1)],(0,100,0,0)))
    card.rules.extend([frames("flame","30%{transform:scale(.93,1.08) rotate(-5deg)}65%{transform:scale(1.05,.95) rotate(4deg)}"),
                       frames("streakRing","0%,8%{stroke-dashoffset:var(--circ)}38%,100%{stroke-dashoffset:var(--earned)}")])
    for x, title, value, run in (
        (236,"Total contributions",data["total"],(through-timedelta(days=364),through)),
        (1044,"Longest streak",longest,long_range),
    ):
        card.put(rect(x-193,125,386,175,"#16181B",15,stroke=BORDER),
                 card.text(title,x,166,21,700,TEXT,"middle"),
                 card.text(num(value),x,225,54,800,ORANGE if x<500 else SAGE,"middle"),
                 card.text(date_range(run),x,269,14,400,MUTED,"middle"))
    cx, cy, r = 640,184,63
    circumference = TAU*r
    prog = current/max(1,longest)
    card.put(circle(cx,cy,r,"#1B1715",stroke="#322924",stroke_width=6),
             circle(cx,cy,r,"none",stroke=ORANGE,stroke_width=6,stroke_linecap="round",
                    stroke_dasharray=f(circumference),stroke_dashoffset=f(circumference*(1-prog)),
                    opacity=1 if current else 0,transform=f"rotate(-90 {cx} {cy})",
                    style=f"--circ:{f(circumference)};--earned:{f(circumference*(1-prog))};{timing('streakRing',8)}"))
    flame = path("M0 8C-19 5-24-10-12-25c-1 10 4 13 7 8 3-5 5-11 1-22 17 9 25 25 17 39C10 5 5 8 0 8z",
                 paint("fire")) + path("M0 5c-8 0-10-7-4-14 0 3 3 4 4 0 6 7 7 14 0 14z","#FFECAB")
    card.put(translate(group(flame,style=f"transform-origin:0px 0px;{timing('flame',1.7)}"),cx,cy-2),
             card.text(num(current),cx,cy+43,38,800,TEXT,"middle"),
             card.text("Current streak · days",cx,278,21,700,TEXT,"middle"),
             card.text(date_range(current_range),cx,304,14,400,MUTED,"middle"))
    card.write()


def render_tetris(data):
    card = Card("07-contribution-tetris", f'Contribution Tetris. 53-week contribution grid. {data["calendar_source"]}.', 442)
    card.head("Contribution Tetris", data["calendar_source"])
    grid_x, grid_y, step, cell = 104, 211, 21, 17
    through = data["calendar_end"]
    end = through+timedelta(days=(5-through.weekday())%7)
    first = end-timedelta(days=370)
    crane_stops = []
    cable_stops = []
    cells, mask = [], []
    days = data["days"]
    first_value = through-timedelta(days=364)
    busiest = max(days, key=lambda day: (days[day], day), default=TODAY)
    b_count = days.get(busiest,0)
    card.defs.extend([
        linear("sweepInk",[(0,"#FFF",0),(49,"#FFF",.77),(100,"#FFF",0)]),
        linear("rail",[(0,"#302D2C",1),(50,"#6F6250",1),(100,"#302D2C",1)]),
    ])
    card.put(rect(85,127,1144,7,paint("rail"),3),rect(85,141,1144,4,"#3B3A37",2))
    for x in range(90,1230,30):
        card.put(line(x,132,x+11,142,"#474342",2))
    labeled = None
    card.rules.extend([
        frames("clear","0%,87%{opacity:1;transform:scale(1)}93%{opacity:1;transform:scale(1.14)}98%,100%{opacity:0;transform:scale(.1)}"),
        frames("sweep","0%,62%{opacity:0;transform:translateX(-210px)}66%{opacity:1}83%,100%{opacity:0;transform:translateX(1280px)}"),
        frames("todayPulse","50%{opacity:.48}"),
        frames("peakTag","0%,57%{opacity:0;transform:translateY(5px)}64%,88%{opacity:1;transform:none}92%,100%{opacity:0}"),
    ])
    for col in range(53):
        x = grid_x+col*step
        sunday = first+timedelta(days=col*7)
        month = (sunday+timedelta(days=6)).replace(day=1)
        if month != labeled and col < 52:
            card.put(card.text(month.strftime("%b"),x,199,12,400,MUTED))
            labeled = month
        stop = col*1.05
        crane_stops.append(f"{stop:.3f}%,{stop+.58:.3f}%{{transform:translateX({x+cell/2}px)}}")
        cable_stops.append(f"{stop:.3f}%,{stop+.53:.3f}%{{transform:translateY(0)}}{stop+.30:.3f}%{{transform:translateY(14px)}}")
        for row in range(7):
            day = sunday+timedelta(days=row)
            y = grid_y+row*step
            if not first_value <= day <= through:
                cells.append(rect(x,y,cell,cell,"#151619",3,stroke="#212327",stroke_dasharray="2 3"))
                continue
            value = days.get(day,0)
            fill = heat(value)
            marker = BUTTER if day == TODAY else (ORANGE if day == busiest and b_count else "none")
            block = rect(x,y,cell,cell,fill,3,stroke=marker,stroke_width=1.5)
            if value:
                block += line(x+4,y+4,x+12,y+4,mix(fill,"#FFFFFF",.16),1,stroke_linecap="round")
            if day == TODAY:
                block += circle(x+8.5,y+8.5,2,BUTTER,style=timing("todayPulse",2.4))
            delay = (stop+.29)*.16 + (6-row)*.024
            # Each element repeats its drop using a per-cell delay on the shared cycle.
            drop_name = f"fall{col}_{row}"
            d = delay/.16
            card.rules.append(frames(drop_name, f"0%,{d:.4f}%{{opacity:0;transform:translateY(-67px)}}{d+1:.4f}%{{opacity:1}}{d+1.9:.4f}%{{transform:translateY(3px)}}{d+2.5:.4f}%{{transform:translateY(-2px)}}{d+3.15:.4f}%,100%{{opacity:1;transform:none}}"))
            cells.append(group(group(block,style=timing(drop_name,16,ease="linear")),
                               style=f"transform-origin:{x+cell/2}px {y+cell/2}px;{timing('clear',16)}"))
            mask.append(rect(x,y,cell,cell,"white",3))
    crane_stops.append(f"72%,87%{{transform:translateX({grid_x+52*step+cell/2}px)}}")
    crane_stops.append(f"96%,100%{{transform:translateX({grid_x+cell/2}px)}}")
    card.rules.extend([frames("crane","".join(crane_stops)),frames("cable","".join(cable_stops))])
    card.defs.append(f'<mask id="cellMask" maskUnits="userSpaceOnUse" x="0" y="0" width="1280" height="442">{"".join(mask)}</mask>')
    crane = rect(-17,119,34,21,BUTTER,5,stroke="#B27922")
    crane += circle(-9,131,3,"#74511F")+circle(9,131,3,"#74511F")
    claw = line(0,139,0,160,BUTTER,2)+path("M-9 168v-8h18v8 M-9 168l3 3 M9 168l-3 3",stroke=ORANGE,stroke_width=2,stroke_linecap="round")
    claw += rect(-5,161,10,10,ORANGE,2)
    crane += group(claw,style=timing("cable",16,ease="linear"))
    card.put(group(crane,transform=f"translate({grid_x+cell/2} 0)",style=timing("crane",16,ease="linear")),
             *cells)
    card.add_motion(group(rect(0,grid_y,200,146,paint("sweepInk"),style=timing("sweep",16)),mask=paint("cellMask")), "")
    for row, label in ((1,"Mon"),(3,"Wed"),(5,"Fri")):
        card.put(card.text(label,45,grid_y+row*step+13,12,400,MUTED))
    if b_count:
        bi = (busiest-first).days
        bx = grid_x+(bi//7)*step+cell/2
        by = grid_y+(bi%7)*step+cell/2
        label = f'{busiest.strftime("%b %d")} · {b_count} contributions'
        label_width = width(label,14,400)+28
        tx = max(grid_x,min(bx-label_width/2,1213-label_width))
        ty = 363
        tag = path(f"M{f(bx)} {f(by+9)}V{ty} H{f(tx+label_width/2)}",stroke="#D09258",stroke_dasharray="2 4",opacity=.85)
        tag += card.pill(label,tx,ty,"#37271F",TEXT,14,14,27)
        card.put(group(tag,style=timing("peakTag",16)))
    card.put(card.text("Less",949,414,12,400,MUTED),card.text("More",1181,414,12,400,MUTED))
    for i, color in enumerate(HEAT):
        card.put(rect(999+i*28,400,18,18,color,4))
    card.write()


def render_ribbon(data):
    card = Card("08-contribution-activity", f'Contribution Activity over the last 60 days. {data["calendar_source"]}.', 393)
    card.head("Contribution Activity", data["calendar_source"])
    card.put(card.text("Last 60 days",44,377,14,400,MUTED))
    through = data["calendar_end"]
    values = [(through-timedelta(days=i),data["days"].get(through-timedelta(days=i),0)) for i in range(59,-1,-1)]
    peak = max(value for _,value in values)
    peak_i = max(range(60),key=lambda i:(values[i][1],i))
    x_start, step, base, depth_x, depth_y = 70, 18.5, 308, 23, 19
    points = [(x_start+i*step, base-6-149*value/max(1,peak)) for i,(_,value) in enumerate(values)]
    card.defs.append(linear("ribbonFace",[(0,"#FF9D50",.93),(53,"#9E482B",.87),(100,"#422822",1)],(0,0,0,100)))
    for j in range(6):
        dy=j*9
        card.put(line(x_start+dy*1.3,base-dy,x_start+59*step+dy*1.3,base-dy,"#2C2D2E"))
    for i in range(0,60,3):
        x = x_start+i*step
        card.put(line(x,base,x+58,base-45,"#2C2D2E"))
    for i in (0,15,30,45,59):
        card.put(card.text(values[i][0].strftime("%b %d"), points[i][0],350,14,400,MUTED,"middle"))
    roof = []
    for i,((x1,y1),(x2,y2)) in enumerate(zip(points,points[1:])):
        ratio = (values[i][1]+values[i+1][1])/max(1,peak*2)
        roof.append(poly([(x1,y1),(x2,y2),(x2+depth_x,y2-depth_y),(x1+depth_x,y1-depth_y)],mix(BUTTER,ORANGE,ratio)))
    ridge = "M"+" L".join(f"{f(x)} {f(y)}" for x,y in points)
    front = path(f"{ridge}V{base}H{x_start}Z",paint("ribbonFace"),stroke="#9E5438",stroke_width="1")
    graph = front + "".join(roof) + path(ridge,stroke=BUTTER,stroke_width=1.5)
    px,py = points[peak_i]
    peak_title = f'{values[peak_i][0].strftime("%b %d")} · {peak} contributions'
    tx = max(45,min(px-70,1010))
    tag = line(px,py-3,px,py-22,BUTTER,stroke_dasharray="2 3")
    tag += card.pill(peak_title,tx,py-52,"#3C2B21",TEXT,14,h=26)
    graph += tag
    card.rules.append(frames("rise","0%,5%{opacity:.35;transform:scaleY(.03)}31%,97%{opacity:1;transform:scaleY(1)}100%{opacity:.35;transform:scaleY(.03)}"))
    dot = '<circle r="6" fill="#FFF1BA" stroke="#704827" stroke-width="2">' + f'<animateMotion path="{ridge}" dur="10s" repeatCount="indefinite"/></circle>'
    still = graph+circle(px,py,5,"#FFF1BA",stroke="#704827",stroke_width=2)
    card.add_motion(group(graph+dot,style=f"transform-origin:{x_start}px {base}px;{timing('rise',10)}"),still)
    card.write()


METALS = {
    "GOLD": ("#72400F", "#BD8030", "#FFF0B7", "#D39A43"),
    "SILVER": ("#43474A", "#8C9699", "#FAF5E8", "#B0BBBA"),
    "BRONZE": ("#61351F", "#A15D3B", "#FFD4A2", "#C68455"),
}
TROPHIES = (
    ("Commits","commits", (150,500,1000)), ("Stars","stars",(5,25,100)),
    ("PRs","prs",(10,50,150)), ("Repos","repos",(10,40,100)),
    ("Followers","followers",(3,15,50)), ("Issues","issues",(5,25,75)),
    ("Years","years",(1,4,8)),
)


def render_trophies(data):
    card = Card("09-trophy-cabinet", f'Trophy Cabinet. Seven threshold-based ranks. {data["source"]}.', 369)
    card.head("Trophy Cabinet", data["source"])
    card.rules.extend([
        frames("floatCup","50%{transform:translateY(-7px)}"),
        frames("metalShine","0%,26%{opacity:0;transform:translateX(-31px)}43%{opacity:.68}66%,100%{opacity:0;transform:translateX(57px)}"),
    ])
    bowl_path = "M-35-45h70l-6 29C26-4 13 5 0 5S-26-4-29-16z"
    card.defs.extend([
        linear("spot",[(0,"#FFE5A0",.14),(100,"#FFE5A0",0)],(0,0,0,100)),
        linear("metalGlint",[(0,"#FFF",0),(50,"#FFF",.74),(100,"#FFF",0)]),
        f'<clipPath id="bowl">{path(bowl_path,"#FFF")}</clipPath>',
    ])
    for tier,(dark,medium,pale,midlight) in METALS.items():
        card.defs.append(linear(tier,[(0,dark,1),(17,medium,1),(42,pale,1),(58,midlight,1),(84,medium,1),(100,dark,1)]))
    for i,(title,key,(bronze,silver,gold)) in enumerate(TROPHIES):
        x = 126+i*171
        value = data[key]
        tier = "GOLD" if value>=gold else "SILVER" if value>=silver else "BRONZE"
        dark,_,pale,_ = METALS[tier]
        metal = paint(tier)
        badge = tier if value>=bronze else "UNRANKED"
        goal = bronze if value<bronze else silver if value<silver else gold
        card.put(poly([(x-9,101),(x+9,101),(x+72,251),(x-72,251)],paint("spot")),
                 shadow(x,253,66,12,.5))
        pedestal = translate(
            rect(-52,14,104,16,"#252629",5)+poly([(-52,14),(-39,1),(40,1),(52,14)],"#3D3A37")+
            line(-48,18,48,18,"#514941"), x,237)
        card.put(pedestal)
        handles = path("M-32-36h-16v9c0 12 8 18 21 16 M32-36h16v9c0 12-8 18-21 16",stroke=metal,stroke_width=5,stroke_linecap="round")
        stem = path("M-5-4h10v18l12 6v6h-34v-6l12-6z",metal,stroke=dark)
        body = path(bowl_path,metal,stroke=dark)
        rim = f'<ellipse{attributes(cx=0,cy=-45,rx=35,ry=6,fill=dark,stroke=pale,stroke_width=2)}/>'
        highlight = group(rect(-28,-47,16,56,paint("metalGlint"),style=timing("metalShine",7,i*.63)),clip_path=paint("bowl"))
        engraving = card.text(badge,0,-17,9,400,"#402B20","middle")
        cup = handles+stem+body+rim+highlight+engraving
        if value<bronze:
            cup = group(cup,opacity=.72)
        card.put(translate(group(cup,style=timing("floatCup",3.2,i*.19)),x,203),
                 card.text(title,x,292,20,700,TEXT,"middle"),
                 card.text(num(value),x,321,20,400,pale,"middle"),
                 rect(x-51,337,102,6,"#29292B",3),
                 rect(x-51,337,102*min(1,value/goal),6,pale,3))
    card.write()


def hexagon(radius):
    return [(radius*math.cos(i*TAU/6),radius*math.sin(i*TAU/6)) for i in range(6)]


def render_achievements(badges, source):
    rows = max(1,math.ceil(len(badges)/5))
    card = Card("10-achievements", f'GitHub Achievements. {source}.', 111+rows*199)
    card.head("GitHub Achievements",source)
    card.rules.extend([frames("hexSpin","0%,4%{transform:scaleX(.08) translateY(10px);opacity:.2}19%,76%,100%{transform:none;opacity:1}83%,89%{transform:scaleX(.15)}")])
    for index,(key,(label,tier)) in enumerate(badges.items()):
        row,i = divmod(index,5)
        count = min(5,len(badges)-row*5)
        x,y = 640+(i-(count-1)/2)*233, 189+row*199
        color = (ORANGE,BUTTER,SAGE,BLUSH,"#D7BB8B")[i]
        emblem = poly([(a,b+7) for a,b in hexagon(62)],darken(color,.33),stroke=darken(color,.5))
        emblem += poly(hexagon(62),darken(color,.21),stroke=color,stroke_width=1.7)
        emblem += poly(hexagon(51),"none",stroke=darken(color,.62),stroke_width=1.2,stroke_dasharray="2 4")
        emblem += glyph(key,-23,-23,46,color)
        if tier>1:
            emblem += card.pill(f"x{tier}",31,32,color,INK,13,10,23)
        card.put(translate(group(emblem,style=timing("hexSpin",9,i*.44)),x,y))
        words = label.split()
        lines = [label]
        if width(label,19,700)>193:
            split = min(range(1,len(words)), key=lambda p: abs(width(" ".join(words[:p]),19,700)-width(" ".join(words[p:]),19,700)),default=0)
            if split:
                lines = [" ".join(words[:split])," ".join(words[split:])]
        for j,value in enumerate(lines):
            size = min(19,215*19/max(1,width(value,19,700)))
            card.put(card.text(value,x,y+86+j*23,size,700,TEXT,"middle"))
    card.write()


def shine(card):
    card.defs.append(linear("shine",[(0,"#FFF",0),(50,"#FFF",.40),(100,"#FFF",0)]))
    card.defs.append(f'<clipPath id="panelClip">{rect(1,1,card.wide-2,card.height-2,"white",17)}</clipPath>')
    card.rules.append(frames("shine","0%,25%{transform:translateX(-220px);opacity:0}42%{opacity:1}72%,100%{transform:translateX(750px);opacity:0}"))
    angled = poly([(-95,0),(-45,0),(80,card.height),(28,card.height)],paint("shine"))
    card.add_motion(group(group(angled,style=timing("shine",7,ease="linear")),clip_path=paint("panelClip")),"")


def render_platforms():
    for i,key in enumerate(PLATFORMS):
        cfg = CONFIG["coding"][key]
        name = ICONS[key]["title"]
        bg = ACCENTS[i]
        card = Card(f"11-{key}", f"{name}. " + (f'{cfg["count"]} solved.' if cfg["count"] is not None else "Solved count pending."), 214, 630, bg)
        card.rules.append(frames("platformFloat","50%{transform:translateY(-8px)}"))
        card.put(group(logo(key,410,24,187,INK,opacity=.12),style=timing("platformFloat",3.8,i*.33)),
                 logo(key,41,26,29,INK),card.text(name,83,52,29,800,INK),
                 card.text(num(cfg["count"]) if cfg["count"] is not None else "—",41,127,62,800,INK),
                 card.text("Solved count pending" if cfg["count"] is None else ("Problems solved" if not cfg["goal"] else f'Problems solved · goal {num(cfg["goal"])}'),44,156,15,400,INK))
        progress = min(1,(cfg["count"] or 0)/cfg["goal"]) if cfg["goal"] else 0
        card.put(rect(44,177,315,8,INK,4,opacity=.22))
        if progress:
            card.put(rect(44,177,315*progress,8,INK,4))
        shine(card)
        card.write()


def render_projects():
    for i, project in enumerate(CONFIG["projects"]):
        color = ACCENTS[i]
        card = Card(f"12-project-{i+1}", f'{project["repo"]}. {" ".join(project["lines"])}', 228, 630, color)
        title_size = min(43,452*43/width(project["repo"],43,800))
        public_x = 535
        card.put(card.text(project["repo"],42,78,title_size,800,INK),
                 card.pill("Public",public_x,42,INK,color,12,12,26))
        for row,value in enumerate(project["lines"]):
            card.put(card.text(value,44,117+row*25,20,500,INK))
        name = project["language"]
        x = 44 + width(name,14,400)+30+15
        card.put(card.pill(name,44,176,INK,color,14,15,30))
        for key in project["tech"]:
            card.put(circle(x+15,191,15,"#FFF",opacity=.32),logo(key,x+7,183,16,INK))
            x += 35
        card.put(path("M558 172h26v26 M584 172l-30 30",stroke=INK,stroke_width=2.6,stroke_linecap="round"))
        shine(card)
        card.write()


def button_data():
    values = [("github","GitHub",f"https://github.com/{USER}"),
              ("gmail","Email",f'mailto:{CONFIG["email"]}'),
              ("linkedin","LinkedIn",CONFIG["linkedin"])]
    return values+[(key, ICONS[key]["title"], CONFIG["coding"][key]["url"] or PLATFORM_URLS[key]) for key in PLATFORMS]


def render_links():
    for index,(key,name,_) in enumerate(button_data()):
        card = Card(f"13-link-{key}",name,87,171)
        color = ACCENTS[index%4]
        short = {"geeksforgeeks":"GeeksforGeeks","hackerrank":"HackerRank"}.get(key,name)
        size = min(13,100*13/max(1,width(short,13,700)))
        card.defs.append(linear("glow",[(0,color,0),(52,color,1),(100,color,0)]))
        card.rules.append(frames("underline","50%{opacity:.35;transform:scaleX(.72)}"))
        card.put(logo(key,74,14,23,color),card.text(short,85.5,57,size,700,TEXT,"middle"),
                 rect(28,71,115,2,paint("glow"),1,style=f"transform-origin:85.5px 72px;{timing('underline',3, index*.19)}"))
        card.write()


def render_footer():
    caption = "Thanks for stopping by — let's build something that scales."
    card = Card("14-footer",caption,98)
    label = ">  "+caption
    x = (1280-width(label,23,400)-12)/2
    animated, still = type_line(card,label,x,57,23,8,"goodbye")
    card.put(line(44,49,152,49,BORDER),line(1128,49,1236,49,BORDER))
    card.add_motion(animated,still)
    card.write()


def render_readme():
    def svg(file,alt,display_width,url=None):
        tag = f'<img src="profile/cards/{file}.svg" alt="{escape(alt,quote=True)}" width="{display_width}" />'
        return f'<a href="{escape(url,quote=True)}">{tag}</a>' if url else tag
    def block(*elements):
        return '<p align="center">\n'+"\n".join(elements)+'\n</p>'
    views = "https://komarev.com/ghpvc/?" + urlencode({"username":USER,"color":"FF8A3D","style":"flat-square","label":"PROFILE VIEWS"})
    blocks = [
        block(svg("01-header",f'{CONFIG["name"]} · {CONFIG["roles"][0]} · {CONFIG["location"]}.', "100%")),
        block(f'<img src="{escape(views,quote=True)}" alt="Profile views" />'),
        block(svg("02-about","About Eric in eight messages","100%")),
        block(svg("03-tech-stack","Tech Stack: 36 frontend, backend and infrastructure tools","100%")),
        block(svg("04-github-stats","GitHub Stats","49%"),svg("05-languages","Most Used Languages","49%")),
        block(svg("06-streak","Contribution Streak","100%")),
        block(svg("07-contribution-tetris","Contribution Tetris: 53-week GitHub activity calendar","100%")),
        block(svg("08-contribution-activity","Contribution Activity over the last 60 days","100%")),
        block(svg("09-trophy-cabinet","Trophy Cabinet: seven threshold-based ranks","100%")),
        block(svg("10-achievements","GitHub Achievements","100%",f"https://github.com/{USER}?tab=achievements")),
        "## Competitive Programming",
    ]
    for i in range(0,len(PLATFORMS),2):
        blocks.append(block(*(svg(f"11-{key}",ICONS[key]["title"],"49%",CONFIG["coding"][key]["url"] or PLATFORM_URLS[key])
                              for key in PLATFORMS[i:i+2])))
    blocks.append("## Featured Projects")
    projects = CONFIG["projects"]
    for i in range(0,len(projects),2):
        blocks.append(block(*(svg(f"12-project-{j+1}",f'{project["repo"]}: {" ".join(project["lines"])}',"49%",
                                  f'https://github.com/{USER}/{project["repo"]}') for j,project in enumerate(projects[i:i+2],start=i))))
    blocks += [block("".join(svg(f"13-link-{key}",name,"13.4%",url) for key,name,url in button_data())),
               block(svg("14-footer","Thanks for stopping by — let's build something that scales.","100%"))]
    directory = Path(os.environ.get("PROFILE_README", ROOT.parent / "README.md"))
    write_if_changed(directory,"\n\n".join(blocks)+"\n")


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    data = sample_data()
    if not OFFLINE and os.environ.get("GITHUB_TOKEN"):
        try:
            data = live_data()
        except (KeyError,TypeError,ValueError,OSError) as error:
            if os.environ.get("GITHUB_ACTIONS") == "true" and (OUT/"01-header.svg").exists() and "Sample GitHub data" not in (OUT/"01-header.svg").read_text():
                raise RuntimeError("Live GitHub data is unavailable. Keeping the previously generated live cards.") from error
            print(f"GraphQL unavailable, rendering labelled sample data: {error}",file=sys.stderr)
    elif not OFFLINE:
        print("GITHUB_TOKEN absent. Rendering available snapshots and labelled sample metrics.",file=sys.stderr)
    avatar, avatar_sample = load_avatar()
    badges, achievement_source = fetch_achievements()
    render_header(data,avatar,avatar_sample)
    render_about(avatar)
    render_stack()
    render_stats(data)
    render_languages(data)
    render_streak(data)
    render_tetris(data)
    render_ribbon(data)
    render_trophies(data)
    render_achievements(badges,achievement_source)
    render_platforms()
    render_projects()
    render_links()
    render_footer()
    render_readme()
    print(f"Rendered {len(list(OUT.glob('*.svg')))} cards to {OUT}")


if __name__ == "__main__":
    main()
