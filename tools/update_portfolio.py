#!/usr/bin/env python3
"""Refresh public GitHub metadata and render a reproducible profile. Stdlib only."""

import argparse
from bisect import bisect_right
import copy
from datetime import date, datetime, timedelta, timezone
import html
import json
import os
from pathlib import Path
import re
import sys
import textwrap
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET

MODULE_ROOT = Path(__file__).resolve().parents[1]
SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
REPO = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
WEEKS = 52
FONT = "-apple-system,BlinkMacSystemFont,Segoe UI,Noto Sans,Helvetica,Arial,sans-serif"
LEVELS = (1, 4, 10, 20)  # weekly contributions that earn the next painted layer
LAYERS = (("red", .34), ("yellow", .56), ("green", .78), ("blue", 1))
LEGEND = {"en": ("Less", "More", 36), "ar": ("أقل", "أكثر", 24)}  # the number is the width of the last word
ARABIC_REGIONS = ",".join(f"ar-{country}" for country in "AE BH DJ DZ EG IQ JO KM KW LB LY MA MR OM PS QA SA SD SO SY TN YE".split())
THEMES = {
    "dark": {"gypsum": "#f3f3ee", "black": "#0d1117", "ink": "#f3f3ee", "soft": "#9aa4af", "red": "#e0433a", "yellow": "#f5b82e", "green": "#31a066", "blue": "#3b82d6"},
    "light": {"gypsum": "#ffffff", "black": "#111418", "ink": "#111418", "soft": "#57606a", "red": "#d1382c", "yellow": "#f3b229", "green": "#23895a", "blue": "#2566b8"},
}
MOTION = "@media (prefers-reduced-motion:no-preference){.paint{animation:paint .5s cubic-bezier(.2,.8,.3,1) calc(var(--week)*40ms) backwards;transform-box:fill-box;transform-origin:center}}@keyframes paint{from{opacity:0;transform:scale(.3)}}"
QATT_URL = "https://ich.unesco.org/en/RL/al-qatt-al-asiri-female-traditional-interior-wall-decoration-01261"
CONTRIBUTIONS_QUERY = "query($login: String!) { user(login: $login) { contributionsCollection { contributionCalendar { weeks { firstDay contributionDays { contributionCount } } } } } }"
CONCLUSIONS = {"success", "failure", "cancelled", "timed_out", "neutral", "skipped", "action_required", "stale", "startup_failure"}


def plain(value, limit=240):
    if not isinstance(value, str):
        raise ValueError("Expected text")
    return " ".join(value.split())[:limit]


def safe_url(value, prefix=None):
    if not isinstance(value, str):
        raise ValueError("Expected a URL")
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.netloc or parts.username or parts.password or any(ord(c) < 32 for c in value):
        raise ValueError("Only public HTTPS links are allowed")
    if prefix and (not value.startswith(prefix) or len(value) > 1000):
        raise ValueError("Unexpected GitHub source URL")
    return value


def iso_date(value):
    if value is None:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("Source timestamp must include timezone")
    return parsed.astimezone(timezone.utc).date().isoformat()


def validate_registry(data):
    if set(data) != {"version", "owner", "discovery_topic", "profile", "projects"} or data["version"] != 1:
        raise ValueError("Unsupported registry structure")
    if not REPO.fullmatch(data["owner"]) or not SLUG.fullmatch(data["discovery_topic"]):
        raise ValueError("Invalid owner or discovery topic")
    if set(data["profile"]) != {"name", "intro"}:
        raise ValueError("Invalid profile fields")
    for key, limit in (("name", 40), ("intro", 110)):
        versions = data["profile"][key]
        if set(versions) != {"en", "ar"} or any(not plain(text, limit) or text != plain(text, limit) for text in versions.values()):
            raise ValueError("Profile text must be short, single-line and written in English and Arabic")
    seen_ids, seen_repos = set(), set()
    allowed = {"id", "name", "visibility", "repository", "question", "summary", "stack", "featured", "publication_basis"}
    for project in data["projects"]:
        if set(project) - allowed or not {"id", "name", "visibility", "summary", "stack", "featured"} <= set(project):
            raise ValueError("Invalid project fields")
        pid = project["id"]
        if not SLUG.fullmatch(pid) or pid in seen_ids:
            raise ValueError("Project IDs must be unique safe filenames")
        seen_ids.add(pid)
        if type(project["featured"]) is not bool:
            raise ValueError("Invalid featured flag")
        for key, limit in (("name", 55), ("question", 80), ("summary", 240)):
            if key in project and (not project[key] or project[key] != plain(project[key], limit)):
                raise ValueError("Project text must be short and single-line")
        if not isinstance(project["stack"], list) or len(project["stack"]) > 6 or any(not isinstance(t, str) or t != plain(t, 24) for t in project["stack"]):
            raise ValueError("Invalid stack labels")
        if project["visibility"] == "public":
            repo = project.get("repository", "")
            if not REPO.fullmatch(repo) or repo.lower() in seen_repos or "publication_basis" in project:
                raise ValueError("Invalid or duplicate public repository")
            seen_repos.add(repo.lower())
        elif project["visibility"] == "summary-only":
            if "repository" in project or not plain(project.get("publication_basis", "")):
                raise ValueError("Private summaries require a publication basis and cannot request repository data")
        else:
            raise ValueError("Invalid project visibility")
    return data


class SourceError(Exception):
    def __init__(self, status=None):
        self.status = status


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self):
        self.token = os.environ.get("GITHUB_TOKEN", "")
        self.opener = build_opener(NoRedirects())

    def get(self, path):
        if not path.startswith(("/repos/", "/users/")) or ".." in path or "#" in path:
            raise ValueError("Unexpected API path")
        return self._request(path)

    def contributions(self, owner):
        return self._request("/graphql", {"query": CONTRIBUTIONS_QUERY, "variables": {"login": owner}})

    def _request(self, path, payload=None):
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10", "User-Agent": "living-portfolio"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode()
        request = Request("https://api.github.com" + path, data=body, headers=headers)
        for attempt in range(2):
            try:
                with self.opener.open(request, timeout=15) as response:
                    raw = response.read(2_000_001)
                    if len(raw) > 2_000_000:
                        raise SourceError()
                    return json.loads(raw)
            except HTTPError as exc:
                if attempt == 0 and (exc.code == 429 or exc.code >= 500):
                    time.sleep(2)
                    continue
                status = 429 if exc.code == 403 and exc.headers.get("X-RateLimit-Remaining") == "0" else exc.code
                raise SourceError(status) from None
            except (URLError, TimeoutError, OSError, ValueError):
                if attempt == 0:
                    time.sleep(1)
                    continue
                raise SourceError() from None


def discover(registry, api):
    projects = []
    registered = {p.get("repository", "").lower() for p in registry["projects"]}
    ids = {p["id"] for p in registry["projects"]}
    for page in range(1, 21):
        batch = api.get(f'/users/{registry["owner"]}/repos?per_page=100&page={page}&type=owner')
        if not isinstance(batch, list):
            raise SourceError()
        for repo in batch:
            if not isinstance(repo, dict) or not isinstance(repo.get("topics", []), list):
                raise SourceError()
            name = repo.get("name", "")
            if repo.get("private") is not False or repo.get("fork") or repo.get("archived") or registry["discovery_topic"] not in repo.get("topics", []):
                continue
            if not REPO.fullmatch(name) or name.lower() in registered or name.lower() == registry["owner"].lower():
                continue
            pid = "auto-" + re.sub(r"[^a-z0-9-]", "-", name.lower())[:65]
            if pid in ids:
                raise ValueError("Discovered project ID collision; register it manually")
            ids.add(pid)
            projects.append({"id": pid, "name": plain(name, 55), "visibility": "public", "repository": name, "summary": plain(repo.get("description") or "Public project. Open the repository for scope, setup and evidence."), "stack": [], "featured": False})
        if len(batch) < 100:
            return sorted(projects, key=lambda p: p["repository"].lower())
    raise SourceError()


def fetch_project(registry, project, api, today):
    path = f'/repos/{registry["owner"]}/{project["repository"]}'
    repo = api.get(path)
    expected = f'{registry["owner"]}/{project["repository"]}'
    if not isinstance(repo, dict) or repo.get("private") is not False or repo.get("full_name", "").lower() != expected.lower():
        raise SourceError(404)
    base_url = "https://github.com/" + expected
    safe_url(repo["html_url"], base_url)
    record = {"status": "current", "checked_on": today, "url": base_url, "language": plain(repo.get("language") or "Not reported", 40), "updated_on": iso_date(repo.get("pushed_at")), "archived": bool(repo.get("archived")), "has_pages": repo.get("has_pages") is True, "release": None, "workflow": None, "release_status": "current", "workflow_status": "current"}
    try:
        release = api.get(path + "/releases/latest")
        if not isinstance(release, dict):
            raise SourceError()
        if release.get("draft") is False and release.get("prerelease") is False:
            record["release"] = {"name": plain(release.get("name") or release["tag_name"], 90), "published_on": iso_date(release["published_at"]), "url": safe_url(release["html_url"], base_url + "/releases/")}
    except (SourceError, KeyError, TypeError, ValueError) as exc:
        if not isinstance(exc, SourceError) or exc.status != 404:
            record["release_status"] = "unavailable"
    try:
        query = urlencode({"branch": repo["default_branch"], "status": "completed", "per_page": 1})
        result = api.get(path + "/actions/runs?" + query)
        if not isinstance(result, dict) or not isinstance(result.get("workflow_runs"), list):
            raise SourceError()
        runs = result["workflow_runs"]
        if runs:
            run = runs[0]
            if not isinstance(run, dict):
                raise SourceError()
            conclusion = run.get("conclusion")
            if conclusion not in CONCLUSIONS:
                raise SourceError()
            record["workflow"] = {"name": plain(run["name"], 70), "conclusion": conclusion, "completed_on": iso_date(run["updated_at"]), "url": safe_url(run["html_url"], base_url + "/actions/runs/")}
    except (SourceError, KeyError, TypeError, ValueError):
        record["workflow_status"] = "unavailable"
    return record


def fetch_activity(registry, api, today):
    calendar = api.contributions(registry["owner"])["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    weeks = calendar["weeks"][-WEEKS:]
    return validate_activity({
        "checked_on": today,
        "first_week": weeks[0]["firstDay"],
        "weeks": [sum(day["contributionCount"] for day in week["contributionDays"]) for week in weeks],
    })


def validate_activity(activity):
    if set(activity) != {"checked_on", "first_week", "weeks"}:
        raise ValueError("Invalid activity fields")
    date.fromisoformat(activity["checked_on"])
    date.fromisoformat(activity["first_week"])
    if len(activity["weeks"]) != WEEKS or any(type(count) is not int or count < 0 for count in activity["weeks"]):
        raise ValueError("Activity needs one count for each of the last 52 weeks")
    return activity


def refresh(registry, previous, api, today):
    date.fromisoformat(today)
    snapshot = {"version": 1, "checked_on": today, "discovery_status": "current", "discovered": [], "projects": {}, "activity": None}
    try:
        snapshot["activity"] = fetch_activity(registry, api, today)
    except (SourceError, LookupError, TypeError, ValueError):
        snapshot["activity"] = copy.deepcopy(previous["activity"])
    try:
        snapshot["discovered"] = discover(registry, api)
    except SourceError:
        snapshot["discovered"] = copy.deepcopy(previous.get("discovered", []))
        snapshot["discovery_status"] = "stale"
    for project in registry["projects"] + snapshot["discovered"]:
        if project["visibility"] != "public":
            continue
        try:
            record = fetch_project(registry, project, api, today)
        except (SourceError, KeyError, TypeError, ValueError) as exc:
            old = previous.get("projects", {}).get(project["id"])
            if isinstance(exc, SourceError) and exc.status in {301, 302, 303, 307, 308, 403, 404, 410}:
                record = {"status": "unavailable", "checked_on": None}
            elif old and old.get("url"):
                record = copy.deepcopy(old)
                record["status"] = "stale"
            else:
                record = {"status": "unavailable", "checked_on": None}
        snapshot["projects"][project["id"]] = record
    validate_snapshot(registry, snapshot)
    return remove_unavailable_discoveries(snapshot)


def remove_unavailable_discoveries(snapshot):
    # Registry summaries have standing publication approval. Discovered descriptions come from the source itself.
    records = snapshot["projects"]
    hidden = {p["id"] for p in snapshot["discovered"] if not records.get(p["id"], {}).get("url")}
    return {
        **snapshot,
        "discovered": [p for p in snapshot["discovered"] if p["id"] not in hidden],
        "projects": {pid: record for pid, record in records.items() if pid not in hidden},
    }


def validate_snapshot(registry, snapshot):
    if set(snapshot) != {"version", "checked_on", "discovery_status", "discovered", "projects", "activity"} or snapshot["version"] != 1 or snapshot["discovery_status"] not in {"current", "stale"}:
        raise ValueError("Invalid snapshot structure")
    if snapshot["checked_on"]:
        date.fromisoformat(snapshot["checked_on"])
    if snapshot["activity"] is not None:
        validate_activity(snapshot["activity"])
    combined = copy.deepcopy(registry)
    if any(p.get("visibility") != "public" or not p.get("id", "").startswith("auto-") for p in snapshot["discovered"]):
        raise ValueError("Discovery can contain only public opt-in projects")
    combined["projects"] += snapshot["discovered"]
    validate_registry(combined)
    public = {p["id"]: p for p in combined["projects"] if p["visibility"] == "public"}
    if set(snapshot["projects"]) - set(public):
        raise ValueError("Snapshot contains unregistered or private data")
    fields = {"status", "checked_on", "url", "language", "updated_on", "archived", "has_pages", "release", "workflow", "release_status", "workflow_status"}
    for pid, record in snapshot["projects"].items():
        if set(record) - fields or record.get("status") not in {"current", "stale", "unavailable"}:
            raise ValueError("Invalid source record")
        if record.get("status") == "unavailable" and set(record) != {"status", "checked_on"}:
            raise ValueError("Unavailable sources cannot retain remote metadata")
        if record.get("status") != "unavailable" and (set(record) != fields or not record.get("checked_on") or not record.get("url") or type(record["has_pages"]) is not bool):
            raise ValueError("Verified and cached records need complete source fields")
        if record.get("updated_on"):
            date.fromisoformat(record["updated_on"])
        if record.get("checked_on"):
            date.fromisoformat(record["checked_on"])
        if record.get("url"):
            base = f'https://github.com/{registry["owner"]}/{public[pid]["repository"]}'
            if record["url"] != base or record.get("release_status") not in {"current", "unavailable"} or record.get("workflow_status") not in {"current", "unavailable"}:
                raise ValueError("Invalid source provenance")
            for key, fields_, prefix in (("release", {"name", "published_on", "url"}, "/releases/"), ("workflow", {"name", "conclusion", "completed_on", "url"}, "/actions/runs/")):
                item = record.get(key)
                if item is not None:
                    if set(item) != fields_:
                        raise ValueError("Unexpected remote fields")
                    safe_url(item["url"], base + prefix)
                    plain(item["name"], 90)
                    item_date = item.get("published_on" if key == "release" else "completed_on")
                    if not item_date:
                        raise ValueError("Evidence needs a source date")
                    date.fromisoformat(item_date)
                    if key == "workflow" and item["conclusion"] not in CONCLUSIONS:
                        raise ValueError("Invalid workflow conclusion")
    return snapshot


def validate_showcases(manifest):
    if set(manifest) != {"version", "projects"} or manifest["version"] != 1 or not isinstance(manifest["projects"], dict):
        raise ValueError("Invalid showcase manifest")
    for pid, item in manifest["projects"].items():
        if not SLUG.fullmatch(pid) or not isinstance(item, dict):
            raise ValueError("Invalid showcase")
        if set(item) - {"first_step", "image", "image_width", "caption", "sources"}:
            raise ValueError("Unknown showcase field")
        for key in {"first_step", "caption"} & set(item):
            if not item[key] or item[key] != plain(item[key]):
                raise ValueError("Showcase text must be short and single-line")
        if "image" in item:
            if not isinstance(item["image"], str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}\.png", item["image"]):
                raise ValueError("Showcase images must be local PNG filenames")
            if "caption" not in item or type(item.get("image_width")) is not int or not 1 <= item["image_width"] <= 1200:
                raise ValueError("Showcase images need a caption and a width")
        if not isinstance(item["sources"], list) or not item["sources"]:
            raise ValueError("Showcases require a pinned source")
        for source in item["sources"]:
            if set(source) != {"label", "path"} or not plain(source["label"], 80) or source["label"] != plain(source["label"], 80):
                raise ValueError("Invalid showcase source")
            path = source["path"]
            if not isinstance(path, str) or not re.fullmatch(r"blob/[a-f0-9]{40}/[A-Za-z0-9._/-]+(#L[0-9]+)?", path) or any(part in {"", ".", ".."} for part in path.split("/")):
                raise ValueError("Showcase sources must name a file at a full Git commit")
    return manifest["projects"]


def validate_lettering(profile, lettering):
    for language, name in profile["name"].items():
        drawn = lettering[language]
        if drawn["text"] != name or type(drawn["width"]) is not int or not re.fullmatch(r"[MLHVQCZ0-9 ,.-]+", drawn["path"]):
            raise ValueError("A changed profile name needs new lettering")
    return lettering


def text(x, y, value, size, color, anchor="start"):
    return f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="400" text-anchor="{anchor}" fill="{color}">{html.escape(value)}</text>'


def svg(width, height, title, description, body):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc"><title id="title">{html.escape(title)}</title><desc id="desc">{html.escape(description)}</desc>{body}</svg>\n'


def number(value):
    return f"{value:.2f}".rstrip("0").rstrip(".")


def line(path, color, width=1.5):
    return f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{width}"/>'


def zigzag(y, rise, step, count):
    return "M" + "L".join(f"{number(step * i)} {number(y + rise * (i % 2))}" for i in range(count + 1))


def diamond(x, y, half_width, half_height):
    w, h = number(half_width), number(half_height)
    return f"M{number(x)} {number(y - half_height)}l{w} {h} -{w} {h} -{w} -{h}z"


def week_mark(level, x, y, half_width, half_height, colors):
    """A dot for a quiet week. Each busier level paints one more layer around the same core."""
    if level == 0:
        return f'<circle cx="{number(x)}" cy="{number(y)}" r="1.6" fill="{colors["ink"]}"/>'
    marks = ""
    for index in reversed(range(level)):
        color, scale = LAYERS[index]
        edge = colors["black"] if index == level - 1 else colors["gypsum"]
        marks += f'<path d="{diamond(x, y, half_width * scale, half_height * scale)}" fill="{colors[color]}" stroke="{edge}" stroke-width=".9"/>'
    return marks


def belt(top, weeks, width, rise, colors):
    """One belt of (position, level, starts a month) weeks, each half a diamond right of the last."""
    count = len(weeks)
    step = width / (count + 1)
    ink, inset = colors["ink"], 1 - 1.9 / step
    first, last = top + 37, top + 37 + 3 * rise

    # A stroke for each week above the belt, longer where a month begins.
    strokes = "".join(f"M{number(step * (i + 1))} {top + 14}v{-13 if month else -5.5}" for i, (_, _, month) in enumerate(weeks))
    body = line(strokes + "".join(f"M0 {y}H{width}" for y in (top + 14.75, top + 27.75, top + 36.25, last + .75, last + 9.25)), ink)
    body += line(f"M0 {top + 32}H{width}M0 {last + 5}H{width}", colors["red"], 4)
    teeth = ""
    for i in range(count + 1):
        color = colors[LAYERS[i % len(LAYERS)][0]]
        teeth += f'<path class="paint" style="--week:{weeks[0][0] + i}" d="M{number(step * i)} {top + 26.5}h{number(step)}l{number(-step / 2)} -10z" fill="{color}"/>'
    body += f'<g stroke="{colors["black"]}" stroke-width=".8">{teeth}</g>'

    # The net: three zigzags make both rows of diamonds, and chevrons finish the edges.
    net = zigzag(first + rise, -rise, step, count + 1) + zigzag(first + rise, rise, step, count + 1) + zigzag(last, -rise, step, count + 1)
    for i in range(count + 2):
        edge, depth = (last, -rise) if i % 2 else (first, rise)
        for scale in (.66, .33):
            points = [(i - scale, edge), (i, edge + depth * scale), (i + scale, edge)]
            net += "M" + "L".join(f"{number(step * column)} {number(y)}" for column, y in points if 0 <= column <= count + 1)
    body += line(net + f"M.5 {first}V{last}M{width - .5} {first}V{last}", ink, .9)

    for i, (position, level, _) in enumerate(weeks):
        mark = week_mark(level, step * (i + 1), first + rise * (1 + i % 2), step * inset, rise * inset, colors)
        body += f'<g class="week paint" style="--week:{position}">{mark}</g>'
    return body, last + 9


def signature(language, profile, lettering, top, width, mobile, with_legend, colors):
    """Name, introduction and legend, measured from the side where the language starts."""
    name, rtl = lettering[language], language == "ar"
    scale = {"en": .0325, "ar": .0385}[language] if mobile else {"en": .046, "ar": .054}[language]
    name_y, intro_y, legend_y = (top + 92, top + 130, top + 28) if mobile else (top + 56, top + 100, top + 38)

    def at(offset):
        return width - offset if rtl else offset

    name_x = number(width - name["width"] * scale if rtl else 0)
    body = f'<path transform="translate({name_x} {name_y}) scale({scale})" d="{name["path"]}" fill="{colors["ink"]}"/>'
    for i, words in enumerate(textwrap.wrap(profile["intro"][language], 36 if mobile else 110)):
        body += text(at(0), intro_y + 25 * i, words, 17, colors["soft"])
    if with_legend:
        less, more, more_width = LEGEND[language]
        first = width - more_width - 124
        body += text(at(first - 20), legend_y + 4.5, less, 15, colors["soft"], anchor="end") + text(at(width), legend_y + 4.5, more, 15, colors["soft"], anchor="end")
        for level in range(len(LAYERS) + 1):
            x = at(first + 26 * level)
            body += line(diamond(x, legend_y, 11, 17), colors["ink"], .9) + week_mark(level, x, legend_y, 9.5, 14.7, colors)
    return body


def header_text(registry, activity):
    profile = registry["profile"]
    description = f'{profile["name"]["en"]}. {profile["intro"]["en"]}'
    if activity:
        description += f' The painted wall has one diamond for each week of public GitHub activity since {activity["first_week"]}. Busier weeks have more layers.'
    return description


def hero(registry, activity, lettering, theme, mobile=False):
    colors, profile = THEMES[theme], registry["profile"]
    width, belts, rise = (360, 2, 22) if mobile else (840, 1, 27)
    weeks = [(i, 0, False) for i in range(WEEKS)]
    if activity:
        start = date.fromisoformat(activity["first_week"])
        weeks = [(i, bisect_right(LEVELS, count), (start + timedelta(weeks=i)).day <= 7) for i, count in enumerate(activity["weeks"])]
    body, top, size = f"<style>{MOTION}</style>", 0, WEEKS // belts
    for i in range(0, WEEKS, size):
        painted, top = belt(top, weeks[i:i + size], width, rise, colors)
        body += painted
    body += line(f"M0 {top + 2.8}H{width}", colors["yellow"], 2.6) + line(f"M0 {top + 5.3}H{width}", colors["ink"])
    arabic, english = (signature(language, profile, lettering, top + 6, width, mobile, bool(activity), colors) for language in ("ar", "en"))
    # Older Safari matches only a plain "ar", while Chrome and Firefox need the visitor's exact region.
    versions = "".join(f'<g systemLanguage="{tags}" direction="rtl">{arabic}</g>' for tags in ("ar", ARABIC_REGIONS))
    body += f"<switch>{versions}<g>{english}</g></switch>"
    return svg(width, top + (194 if mobile else 114), profile["name"]["en"], header_text(registry, activity), body)


def project_diamond(level, title):
    """The wall's diamond at text size, in colors that stand out on both white and dark pages."""
    colors = {**THEMES["dark"], "ink": "#768390"}
    body = line(diamond(12, 18, 11, 17), colors["ink"], 1.2) + week_mark(level, 12, 18, 9.5, 14.7, colors)
    return svg(24, 36, title, "Every layer is painted when a project has a live demo.", body)


def picture(name, alt):
    escaped = html.escape(alt, quote=True)
    return f'<picture>\n  <source media="(max-width: 900px) and (prefers-color-scheme: dark)" srcset="assets/portfolio/{name}-mobile-dark.svg">\n  <source media="(max-width: 900px) and (prefers-color-scheme: light)" srcset="assets/portfolio/{name}-mobile-light.svg">\n  <source media="(prefers-color-scheme: dark)" srcset="assets/portfolio/{name}-dark.svg">\n  <source media="(prefers-color-scheme: light)" srcset="assets/portfolio/{name}-light.svg">\n  <img src="assets/portfolio/{name}-light.svg" width="100%" alt="{escaped}">\n</picture>'


def escape_text(value):
    return html.escape(value).replace("|", "&#124;")


def link(url, label):
    return f'<a href="{html.escape(safe_url(url), quote=True)}">{escape_text(label)}</a>'


def source_note(record):
    if not record or record["status"] == "unavailable":
        return "Source unavailable"
    notes = []
    if record["status"] == "stale":
        notes.append("Cached source last verified " + record["checked_on"])
    if record["archived"]:
        notes.append("Archived repository")
    return " · ".join(notes)


def demo_links(owner, project, record):
    return [link(f'https://{owner.lower()}.github.io/{project["repository"]}/', "Open demo")] if record.get("has_pages") else []


def project_row(owner, project, record):
    """Name and question on one line, answer and links on the next."""
    diamond_name = "demo" if record.get("has_pages") else "code"
    question = f' · {escape_text(project["question"])}' if "question" in project else ""
    code = [link(record["url"], "Code")] if record.get("url") else []
    links = " · ".join(filter(None, [*demo_links(owner, project, record), *code, source_note(record)]))
    return (f'<p><picture><img src="assets/portfolio/{diamond_name}.svg" width="14" align="absmiddle" alt=""></picture> <b>{escape_text(project["name"])}</b>{question}<br>\n'
            f'{escape_text(project["summary"])} {links}</p>')


def run_item(owner, project, record, case):
    """What to do first, for a project that opens in the browser. Pinned notebooks open in Colab."""
    links = demo_links(owner, project, record)
    notebooks = [source["path"] for source in case.get("sources", []) if source["path"].endswith(".ipynb")]
    if notebooks and record.get("url"):
        links.append(link(f'https://colab.research.google.com/github/{owner}/{project["repository"]}/{notebooks[0]}', "Open in Colab"))
    if not links:
        return None
    return f'<li><b>{escape_text(project["name"])}</b> · {escape_text(case.get("first_step", project["summary"]))} {" · ".join(links)}</li>'


def code_item(project, record, case):
    """The files that back a project's answer, each pinned to one commit."""
    if not record.get("url"):
        return None
    stack = ", ".join(project["stack"]) or record["language"]
    links = [link(f'{record["url"]}/{source["path"]}', source["label"]) for source in case.get("sources", [])] or [link(record["url"], "Repository")]
    image = f'<br>\n<img src="assets/showcases/{case["image"]}" width="{case["image_width"]}" alt="{escape_text(case["caption"])}">' if "image" in case else ""
    return f'<li><b>{escape_text(project["name"])}</b> · {escape_text(stack)}<br>\n{" · ".join(links)}{image}</li>'


def project_sections(owner, public, private, records, cases):
    legend = ["A painted diamond marks a live demo."] if any(record.get("has_pages") for record in records.values()) else []
    sections = ["## Projects", *legend, *(project_row(owner, project, records.get(project["id"], {})) for project in public)]
    if private:
        names = " and ".join(filter(None, (", ".join(private[:-1]), private[-1])))
        sections.append(f"<p>Private work: {escape_text(names)}. Their code is not public.</p>")
    evidence = [(project, records.get(project["id"], {}), cases.get(project["id"], {})) for project in public]
    paths = {"Run something now": [run_item(owner, *known) for known in evidence], "Read the code": [code_item(*known) for known in evidence]}
    for label, items in paths.items():
        if any(items):
            # Browsers keep only one <details> open among those that share a name.
            sections.append(f'<details name="paths">\n<summary>{label}</summary>\n<ul>\n' + "\n".join(filter(None, items)) + "\n</ul>\n</details>")
    return sections


def source_row(project, record):
    if not record.get("url"):
        return f'| {escape_text(project["name"])} | Unavailable | | | |'
    check = "Cached" if record["status"] == "stale" else "Current"
    cells = [link(record["url"], project["name"]), f'{check} · {record["checked_on"]}', record["updated_on"] or "Not reported"]
    for key, day in (("release", "published_on"), ("workflow", "completed_on")):
        found = record[key]
        if found:
            label = found["name"] + (f': {found["conclusion"]}' if key == "workflow" else "")
            cells.append(f'{link(found["url"], label)} · {found[day]}')
        else:
            cells.append("Could not verify" if record[key + "_status"] == "unavailable" else "None reported")
    return "| " + " | ".join(cells) + " |"


def source_sections(public, records, activity):
    wall = [f'The wall shows my public GitHub activity as of {activity["checked_on"]} (UTC).'] if activity else []
    table = ["| Project | Source check | Last push | Latest release | Latest workflow |", "|:---|:---|:---|:---|:---|"]
    table += [source_row(project, records.get(project["id"], {})) for project in public]
    return [*wall, "\n".join(table), "These checks cover the sources only. Model quality, production readiness and financial performance need their own evidence."]


def fill(readme, name, sections):
    """Replace what sits between one pair of markers and keep the handwritten text around it."""
    start, end = f"<!-- {name}:start -->", f"<!-- {name}:end -->"
    if readme.count(start) != 1 or readme.count(end) != 1 or readme.index(start) > readme.index(end):
        raise ValueError(f"README must contain one ordered {name} block")
    before, rest = readme.split(start)
    return before + "\n\n".join([start, *sections, end]) + rest.split(end)[1]


def render(registry, snapshot, readme, showcases=None):
    validate_registry(registry)
    validate_snapshot(registry, snapshot)
    snapshot = remove_unavailable_discoveries(snapshot)
    if showcases is None:
        showcases = json.loads((MODULE_ROOT / "portfolio/showcases.json").read_text(encoding="utf-8"))
    cases = validate_showcases(showcases)
    lettering = validate_lettering(registry["profile"], json.loads((MODULE_ROOT / "portfolio/lettering.json").read_text(encoding="utf-8")))
    activity, records = snapshot["activity"], snapshot["projects"]
    projects = registry["projects"] + snapshot["discovered"]
    public = sorted((q for q in projects if q["visibility"] == "public"), key=lambda q: not q["featured"])
    private = [q["name"] for q in projects if q["visibility"] == "summary-only"]
    outputs = {"assets/portfolio/demo.svg": project_diamond(len(LAYERS), "Live demo"), "assets/portfolio/code.svg": project_diamond(0, "Code only")}
    for theme in THEMES:
        outputs[f"assets/portfolio/hero-{theme}.svg"] = hero(registry, activity, lettering, theme)
        outputs[f"assets/portfolio/hero-mobile-{theme}.svg"] = hero(registry, activity, lettering, theme, mobile=True)
    wall = "Each diamond is one week of my public GitHub activity. More layers, more work.<br>" if activity else ""
    blocks = {
        "header": [picture("hero", header_text(registry, activity)), f'<p>{wall}Inspired by {link(QATT_URL, "Al-Qatt Al-Asiri")}, painted by the women of Asir.</p>'],
        "projects": project_sections(registry["owner"], public, private, records, cases),
        "sources": source_sections(public, records, activity),
    }
    for name, sections in blocks.items():
        readme = fill(readme, name, sections)
    outputs["README.md"] = readme
    outputs["portfolio/snapshot.json"] = json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    for name, content in outputs.items():
        if name.endswith(".svg"):
            root = ET.fromstring(content)
            tags = {el.tag.rsplit("}", 1)[-1] for el in root.iter()}
            styles = {el.text for el in root.iter() if el.tag.endswith("}style")}
            if tags - {"svg", "title", "desc", "style", "switch", "circle", "path", "text", "g"} or styles - {MOTION}:
                raise ValueError("Unexpected SVG content")
    return outputs


def write_outputs(root, outputs, check=False):
    generated = root / "assets" / "portfolio"
    existing = {p.relative_to(root).as_posix() for p in generated.glob("*.svg")} if generated.exists() else set()
    removed = existing - set(outputs)
    changed = [name for name, content in outputs.items() if not (root / name).exists() or (root / name).read_text(encoding="utf-8") != content]
    if check:
        if changed or removed:
            raise ValueError("Generated files need refresh: " + ", ".join(sorted(changed + list(removed))))
        return
    for name in changed + list(removed):
        target = root / name
        if not target.resolve().is_relative_to(root.resolve()) or target.is_symlink():
            raise ValueError("Unsafe output path")
    for name in changed:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        temporary.write_text(outputs[name], encoding="utf-8", newline="\n")
        temporary.replace(target)
    for name in removed:
        target = root / name
        if target.resolve().parent != generated.resolve() or target.is_symlink():
            raise ValueError("Unsafe generated file cleanup")
        target.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--refresh", action="store_true", help="Fetch public GitHub metadata")
    mode.add_argument("--check", action="store_true", help="Verify deterministic generated output offline")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    try:
        registry = validate_registry(json.loads((root / "portfolio/projects.json").read_text(encoding="utf-8")))
        cache = root / "portfolio/snapshot.json"
        snapshot = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {"version": 1, "checked_on": None, "discovery_status": "stale", "discovered": [], "projects": {}, "activity": None}
        validate_snapshot(registry, snapshot)
        if args.refresh:
            snapshot = refresh(registry, snapshot, GitHub(), datetime.now(timezone.utc).date().isoformat())
        outputs = render(registry, snapshot, (root / "README.md").read_text(encoding="utf-8"))
        write_outputs(root, outputs, args.check)
        states = [r["status"] for r in snapshot["projects"].values()]
        print(f'Portfolio {"verified" if args.check else "rendered"}: {len(outputs)} files; {states.count("current")} current, {states.count("stale")} cached, {states.count("unavailable")} unavailable sources.')
    except (ValueError, KeyError, TypeError, OSError, ET.ParseError):
        print("Portfolio validation failed. Check registry, snapshot and generated-block structure; no source payloads are logged.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
