"""Rebuild assets/js/search-index.js from HTML pages and catalog metadata.

Run whenever product pages are added or updated:
    python scripts/update-search-index.py
"""

from __future__ import annotations

import html
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEARCH_INDEX_PATH = ROOT / "assets" / "js" / "search-index.js"
CATALOG_PATH = ROOT / "assets" / "js" / "catalog-data.js"

EXTRA_KNOWN_URLS = [
    "/infant-care/infant-warmer/",
    "/certificates/",
]


def clean_text(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def strip_brand_suffix(page_title: str) -> str:
    return re.sub(r"\s*[–\-|]\s*Medi Waves Inc\.?$", "", page_title, flags=re.I).strip()


def resolve_html_file(url: str) -> pathlib.Path | None:
    rel = url.strip("/")
    candidate = (ROOT / rel / "index.html") if rel else (ROOT / "index.html")
    return candidate if candidate.exists() else None


def extract_page_metadata(html_path: pathlib.Path, url: str) -> dict[str, object] | None:
    content = html_path.read_text(encoding="utf-8", errors="ignore")
    if re.search(r'http-equiv=["\']refresh["\']', content, re.I):
        return None

    title_m = re.search(r"<title[^>]*>(.*?)</title>", content, re.S | re.I)
    page_title = strip_brand_suffix(clean_text(title_m.group(1))) if title_m else ""

    h1_m = re.search(
        r'<div[^>]+class="[^"]*page-title-title[^"]*"[^>]*>.*?<h1[^>]*>(.*?)</h1>',
        content,
        re.S | re.I,
    )
    h1_title = clean_text(h1_m.group(1)) if h1_m else ""

    h2_m = re.search(
        r'elementor-widget-heading[^>]*>.*?<h2[^>]*>(.*?)</h2>',
        content,
        re.S | re.I,
    )
    h2_title = clean_text(h2_m.group(1)) if h2_m else ""

    meta_kw_m = re.search(
        r'<meta\s+name=["\']keywords["\']\s+content=["\']([^"\']+)["\']',
        content,
        re.I,
    )
    meta_keywords = (
        [k.strip() for k in html.unescape(meta_kw_m.group(1)).split(",") if k.strip()]
        if meta_kw_m
        else []
    )

    pipe_keywords: list[str] = []
    for p_m in re.finditer(
        r'class="elementor-text-editor[^"]*"[^>]*>.*?<p[^>]*>(.*?)</p>',
        content,
        re.S | re.I,
    ):
        p_text = clean_text(p_m.group(1))
        if p_text.count("|") >= 3:
            pipe_keywords.extend(k.strip() for k in p_text.split("|") if k.strip())
            break

    # Treat H1/H2 as authoritative when both exist, agree, and are not a stale cloned "Defibrillator" header.
    is_stale_defib_clone = (
        "defibrillator" in h1_title.lower() and "defibrillator" not in url.lower()
    )
    has_updated_heading = (
        bool(h1_title)
        and bool(h2_title)
        and h1_title.lower() == h2_title.lower()
        and not is_stale_defib_clone
    )

    return {
        "page_title": page_title,
        "h1_title": "" if is_stale_defib_clone else h1_title,
        "h2_title": h2_title,
        "has_updated_heading": has_updated_heading,
        "keywords": meta_keywords + pipe_keywords,
    }


def load_existing_entries() -> dict[str, list[str]]:
    by_url: dict[str, list[str]] = {}
    if not SEARCH_INDEX_PATH.exists():
        return by_url

    text = SEARCH_INDEX_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        r'\{\s*title:\s*("(?:\\.|[^"])*"),\s*url:\s*("(?:\\.|[^"])*")'
    )
    for title_json, url_json in pattern.findall(text):
        title = json.loads(title_json)
        url = json.loads(url_json)
        by_url.setdefault(url, [])
        if title not in by_url[url]:
            by_url[url].append(title)
    return by_url


def load_catalog_entries() -> dict[str, str]:
    catalog: dict[str, str] = {}
    if not CATALOG_PATH.exists():
        return catalog

    text = CATALOG_PATH.read_text(encoding="utf-8")
    for name, url in re.findall(r'name:\s*"([^"]+)",\s*url:\s*"([^"]+)"', text):
        catalog.setdefault(url, name)
    return catalog


def build_index() -> list[dict[str, str]]:
    existing_by_url = load_existing_entries()
    catalog_by_url = load_catalog_entries()

    all_urls: list[str] = list(existing_by_url.keys())
    for url in list(catalog_by_url.keys()) + EXTRA_KNOWN_URLS:
        if url not in existing_by_url:
            all_urls.append(url)

    records: list[dict[str, str]] = []
    for url in all_urls:
        html_file = resolve_html_file(url)
        if not html_file:
            continue

        meta = extract_page_metadata(html_file, url)
        if meta is None:
            continue

        curated_titles = existing_by_url.get(url, [])
        catalog_name = catalog_by_url.get(url, "")

        if meta["has_updated_heading"]:
            display_title = str(meta["h1_title"])
        elif curated_titles:
            display_title = curated_titles[0]
        elif catalog_name:
            display_title = catalog_name
        elif meta["h1_title"]:
            display_title = str(meta["h1_title"])
        else:
            display_title = str(meta["page_title"])

        if not display_title:
            continue

        # Collect alternate titles, SEO title, headings, and product keywords for search matching.
        raw_terms: list[str] = []
        raw_terms.extend(curated_titles)
        if catalog_name:
            raw_terms.append(catalog_name)
        for key in ("page_title", "h1_title", "h2_title"):
            val = str(meta[key])
            if val:
                raw_terms.append(val)
        raw_terms.extend(meta["keywords"])  # type: ignore[arg-type]

        seen_lower: set[str] = {display_title.lower()}
        deduped_terms: list[str] = []
        for term in raw_terms:
            norm = term.strip()
            if not norm:
                continue
            low = norm.lower()
            if low in seen_lower:
                continue
            seen_lower.add(low)
            deduped_terms.append(norm)

        entry: dict[str, str] = {"title": display_title, "url": url}
        if deduped_terms:
            entry["keywords"] = " | ".join(deduped_terms)
        records.append(entry)

    records.sort(key=lambda r: r["title"].lower())
    return records


def write_search_index(records: list[dict[str, str]]) -> None:
    lines = [
        "/**",
        " * Medi Waves Inc. - Site search index.",
        " * Auto-generated list of {title, url, keywords} for every real page.",
        " * Regenerate anytime with: python scripts/update-search-index.py",
        " */",
        "window.MW_SEARCH_INDEX = [",
    ]
    for rec in records:
        if "keywords" in rec:
            lines.append(
                f'  {{ title: {json.dumps(rec["title"], ensure_ascii=False)}, '
                f'url: {json.dumps(rec["url"], ensure_ascii=False)}, '
                f'keywords: {json.dumps(rec["keywords"], ensure_ascii=False)} }},'
            )
        else:
            lines.append(
                f'  {{ title: {json.dumps(rec["title"], ensure_ascii=False)}, '
                f'url: {json.dumps(rec["url"], ensure_ascii=False)} }},'
            )
    lines.append("];")
    SEARCH_INDEX_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    records = build_index()
    write_search_index(records)
    print(f"Generated {SEARCH_INDEX_PATH.relative_to(ROOT)} with {len(records)} entries.")


if __name__ == "__main__":
    main()
