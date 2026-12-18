#!/usr/bin/env python3
"""Fetch openly licensed real camera footage from Wikimedia Commons for the VACE LoRA.

Pexels and Pixabay terms forbid bulk or automated downloading for machine learning, so the
real-footage dataset comes from Wikimedia Commons, where every file carries a free licence
(public domain, CC0 or CC BY by default; CC BY-SA only with --allow-sa).

For each theme in --themes (default: config/photoreal_footage_themes.txt) the script searches
Commons for videos at least --min-width wide, keeps files whose licence is allowed and whose
title, description and categories don't mark them as animation, CGI, screen capture or similar,
then downloads a transcode near --target-height (or the original if none).

Output (resumable; already downloaded files are skipped):
  OUT/videos/<n>.webm|mp4|ogv
  OUT/captions.csv      file,caption           -> feed to photoreal_finetune_prep.py --src OUT/videos
  OUT/attribution.csv   file,title,page,license,artist,theme
  OUT/review.html       poster frames to prune bad clips by hand (delete the file, re-run prep)

Example:
  python scripts/photoreal_fetch_commons.py --out data/commons_raw --per-theme 15
  python scripts/photoreal_finetune_prep.py --src data/commons_raw/videos --out data/vace_real \
      --registry-colors "json registry exports/motion-registries-2026-02-21.json" --max-segments 2
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "video-dataset-fetch/1.0 (python-urllib)"


def set_contact(contact: str) -> None:
    """Wikimedia's User-Agent policy needs a contact (URL or email); media downloads get HTTP 429 without one."""
    global USER_AGENT
    if contact:
        USER_AGENT = f"video-dataset-fetch/1.0 ({contact}) python-urllib"

ALLOWED_LICENSE = re.compile(r"^(cc0|public domain|pd\b|pd-|cc by \d|cc-by-\d|cc by$|cc-by$)", re.I)
SA_LICENSE = re.compile(r"^(cc by-sa|cc-by-sa)", re.I)
NOT_FOOTAGE = re.compile(
    r"\b(animation|animated|cgi|computer[- ]generated|render(ed|ing)?|simulation|screen ?(cast|capture|recording)|"
    r"screenshot|slideshow|diagram|infographic|cartoon|lecture|interview|presentation|podcast|tutorial|"
    r"gameplay|video game|visuali[sz]ation|blender|3d model|time-?lapse of (a )?map|speech|press conference)\b",
    re.I,
)


def license_ok(short_name: str, allow_sa: bool = False) -> bool:
    s = (short_name or "").strip()
    if not s:
        return False
    if SA_LICENSE.match(s):
        return allow_sa
    if re.search(r"\bnc\b|-nc|\bnd\b|-nd", s, re.I):
        return False
    return bool(ALLOWED_LICENSE.match(s))


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def looks_like_footage(*texts: str) -> bool:
    return not any(NOT_FOOTAGE.search(t or "") for t in texts)


def pick_derivative(derivatives: list[dict], original_url: str, target_height: int = 720) -> str:
    """Choose the transcode whose height is closest to target_height (at least 360), else the original."""
    best, best_d = None, None
    for d in derivatives or []:
        if not str(d.get("type", "")).startswith("video/"):
            continue
        h = int(d.get("height") or 0)
        if h < 360:
            continue
        dist = abs(h - target_height)
        if best_d is None or dist < best_d:
            best, best_d = d.get("src"), dist
    return best or original_url


def caption_from(title: str, description: str, theme: str, max_len: int = 220) -> str:
    name = re.sub(r"^File:", "", title)
    name = re.sub(r"\.[a-z0-9]+$", "", name, flags=re.I).replace("_", " ")
    desc = strip_html(description)
    base = desc if 12 <= len(desc) <= 400 else name
    base = re.sub(r"\s+", " ", base).strip(" .")
    if len(base) > max_len:
        base = base[:max_len].rsplit(" ", 1)[0]
    if theme and theme.lower() not in base.lower():
        base = f"{theme}: {base}"
    return base


def api_get(params: dict, retries: int = 5) -> dict:
    """GET the Commons API. Commons throttles with HTTP 200 + {"error": ...}, so treat that as a retry."""
    q = urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})
    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": USER_AGENT})
    for attempt in range(retries):
        wait = 2 ** attempt * 5
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                data = json.load(r)
            if "error" not in data:
                return data
            err = data["error"]
            if attempt == retries - 1:
                raise RuntimeError(f"API error: {err.get('code')}: {err.get('info')}")
        except urllib.error.HTTPError as e:
            if attempt == retries - 1:
                raise
            try:
                wait = max(wait, int(e.headers.get("Retry-After") or 0))
            except ValueError:
                pass
        except RuntimeError:
            raise
        except Exception:
            if attempt == retries - 1:
                raise
        time.sleep(wait)
    return {}


def search_theme(theme: str, min_width: int, limit: int) -> list[dict]:
    data = api_get({
        "action": "query",
        "generator": "search",
        "gsrsearch": f"{theme} filetype:video filew:>{min_width - 1}",
        "gsrnamespace": 6,
        "gsrlimit": min(50, max(limit * 3, 10)),
        "prop": "videoinfo|categories",
        "viprop": "url|size|mime|extmetadata|derivatives",
        "viurlwidth": 320,
        "cllimit": "max",
        "clshow": "!hidden",
    })
    return (data.get("query") or {}).get("pages") or []


def download(url: str, dest: Path) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    tmp.replace(dest)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--themes", type=Path, default=Path("config/photoreal_footage_themes.txt"))
    ap.add_argument("--per-theme", type=int, default=15)
    ap.add_argument("--min-width", type=int, default=1280)
    ap.add_argument("--min-seconds", type=float, default=4.0)
    ap.add_argument("--max-seconds", type=float, default=600.0)
    ap.add_argument("--target-height", type=int, default=720)
    ap.add_argument("--allow-sa", action="store_true", help="also accept CC BY-SA files")
    ap.add_argument("--contact", default=os.environ.get("COMMONS_CONTACT", ""),
                    help="URL or email for the User-Agent, required by Wikimedia (or env COMMONS_CONTACT)")
    ap.add_argument("--download-delay", type=float, default=4.0, help="seconds between downloads")
    ap.add_argument("--dry-run", action="store_true", help="list matches without downloading")
    args = ap.parse_args()
    set_contact(args.contact)
    if not args.contact and not args.dry_run:
        print("warning: no --contact; Wikimedia throttles media downloads without one (HTTP 429)", file=sys.stderr)

    themes = [t.strip() for t in args.themes.read_text(encoding="utf-8").splitlines()
              if t.strip() and not t.startswith("#")]
    vids = args.out / "videos"
    vids.mkdir(parents=True, exist_ok=True)
    attr_path, cap_path = args.out / "attribution.csv", args.out / "captions.csv"
    rows: dict[str, dict] = {}
    if attr_path.exists():
        with open(attr_path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                rows[r["title"]] = r
    captions: dict[str, str] = {}
    if cap_path.exists():
        with open(cap_path, newline="", encoding="utf-8") as f:
            captions = {r["file"]: r["caption"] for r in csv.DictReader(f)}

    def save() -> None:
        with open(attr_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["file", "title", "page", "license", "artist", "theme", "poster"])
            w.writeheader()
            w.writerows(rows.values())
        with open(cap_path, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["file", "caption"])
            w.writerows(sorted(captions.items()))

    n_next = len(rows)
    for theme in themes:
        kept = sum(1 for r in rows.values() if r["theme"] == theme)
        if kept >= args.per_theme:
            continue
        try:
            pages = search_theme(theme, args.min_width, args.per_theme)
        except Exception as e:  # network hiccup: move on, re-run resumes
            print(f"[{theme}] search failed: {e}", file=sys.stderr)
            continue
        for p in pages:
            if kept >= args.per_theme:
                break
            title = p.get("title", "")
            if title in rows:
                continue
            info = (p.get("videoinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            lic = (meta.get("LicenseShortName") or {}).get("value", "")
            desc = (meta.get("ImageDescription") or {}).get("value", "")
            cats = " ".join(c.get("title", "") for c in p.get("categories") or [])
            dur = float(info.get("duration") or 0)
            if not license_ok(lic, args.allow_sa):
                continue
            if not looks_like_footage(title, strip_html(desc), cats):
                continue
            if not (args.min_seconds <= dur <= args.max_seconds):
                continue
            url = pick_derivative(info.get("derivatives") or [], info.get("url", ""), args.target_height)
            if not url:
                continue
            ext = Path(urllib.parse.urlparse(url).path).suffix.lower()
            ext = ext if ext in (".webm", ".mp4", ".ogv", ".mov", ".mkv") else ".webm"
            fname = f"{n_next:04d}{ext}"
            print(f"[{theme}] {fname} {lic} {dur:.0f}s {title}")
            if not args.dry_run:
                try:
                    time.sleep(args.download_delay)
                    download(url, vids / fname)
                except Exception as e:
                    print(f"  download failed: {e}", file=sys.stderr)
                    continue
            rows[title] = {
                "file": fname, "title": title, "page": info.get("descriptionurl", ""), "license": lic,
                "artist": strip_html((meta.get("Artist") or {}).get("value", "")), "theme": theme,
                "poster": info.get("thumburl", ""),
            }
            captions[fname] = caption_from(title, desc, theme)
            n_next += 1
            kept += 1
            if not args.dry_run:
                save()
        time.sleep(5.0)

    if not args.dry_run:
        save()
        cards = "\n".join(
            f'<figure><img src="{html.escape(r["poster"])}" loading="lazy"><figcaption>{html.escape(r["file"])} · '
            f'{html.escape(r["theme"])}<br><a href="{html.escape(r["page"])}">{html.escape(r["license"])}</a> · '
            f'{html.escape(captions.get(r["file"], "")[:120])}</figcaption></figure>'
            for r in rows.values())
        (args.out / "review.html").write_text(
            "<!doctype html><meta charset=utf-8><title>Commons footage review</title><style>body{font:13px sans-serif;"
            "display:flex;flex-wrap:wrap;gap:8px}figure{width:320px;margin:0}img{width:320px}</style>" + cards,
            encoding="utf-8")
    print(f"{len(rows)} clips listed in {attr_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
