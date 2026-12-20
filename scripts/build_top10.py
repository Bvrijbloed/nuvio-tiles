#!/usr/bin/env python3
"""Verbeterde Nederlandse Top 10 voor AIOMetadata (Nuvio Familie Studio).

Leest de Nederlandse lijsten van de fp-crawler (dezelfde bron die AIOMetadata voor zijn
FlixPatrol-catalogi gebruikt), past top10/corrections.json toe en schrijft per lijst een
statische Stremio-catalogus naar top10/catalog/<type>/<id>.json. AIOMetadata leest die
als "custom"-catalogus in en maakt posters en metadata zelf, zoals bij FlixPatrol.

Waarom: de crawler koppelt een titel op naam aan TMDB en pakt de eerste treffer. Bij een
Nederlands programma met een buitenlandse naamgenoot (Beauty and the Geek, The Voice Kids)
wordt dat de buitenlandse versie. De Studio vindt zulke gevallen elke dag en zet ze in
corrections.json; dit script zet ze recht.

Veilig: lukt het ophalen niet, of is de crawler-data ouder dan wat er al staat, dan blijven
de bestaande lijsten staan (exit 0, niets veranderd). Geen sleutels nodig.
"""
from __future__ import annotations

import json
import re
import sys
import unicodedata
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

CRAWLER_URL = "https://raw.githubusercontent.com/0xConstant1/fp-crawler/main/catalogs/netherlands.json"
ROOT = Path(__file__).resolve().parent.parent / "top10"
SERVICE_NAMES = {
    "netflix": "Netflix", "hbo-max": "HBO Max", "disney": "Disney+", "amazon-prime": "Prime Video",
    "apple-tv": "Apple TV+", "videoland": "Videoland", "skyshowtime": "SkyShowtime", "viaplay": "Viaplay",
    "amazon": "Amazon (huur)", "apple-tv-store": "Apple TV (huur)", "google": "Google Play", "rakuten-tv": "Rakuten TV",
}


def norm_title(value: str) -> str:
    """Zelfde normalisatie als de crawler (tmdb.py normalize_title)."""
    s = unicodedata.normalize("NFD", (value or "").casefold())
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def ref_of(media_type: str, tmdb_id: int) -> str:
    return f"{'tv' if media_type == 'tv' else 'movie'}:{int(tmdb_id)}"


def load_corrections(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for c in data.get("corrections", []):
        to = str(c.get("to", ""))
        if not re.fullmatch(r"(tv|movie):\d+", to):
            continue
        frm = c.get("from")
        if frm is not None and not re.fullmatch(r"(tv|movie):\d+", str(frm)):
            continue
        title = norm_title(str(c.get("title", "")))
        if not title:
            continue
        out.append({"from": frm, "to": to, "title": title, "charts": c.get("charts")})
    return out


def apply_corrections(chart_id: str, entry: dict, corrections: list[dict]) -> tuple[str | None, str | None]:
    """Geeft (ref, toegepaste correctie-id) terug. Een correctie geldt alleen bij dezelfde titel én hetzelfde
    oude nummer (of bij een titel zonder nummer als from null is), zodat een andere titel nooit geraakt wordt."""
    tm = entry.get("tmdb") or None
    current = ref_of(tm["media_type"], tm["id"]) if tm and tm.get("id") else None
    title = norm_title(entry.get("title", ""))
    for c in corrections:
        if c["title"] != title:
            continue
        if c["charts"] and chart_id not in c["charts"]:
            continue
        if c["from"] == current:
            return c["to"], f"{current}->{c['to']}"
    return current, None


def meta_item(ref: str, name: str) -> dict:
    kind, num = ref.split(":")
    return {"id": f"tmdb:{num}", "type": "series" if kind == "tv" else "movie", "name": name}


def catalog_files(chart_id: str) -> list[tuple[str, str, str]]:
    """(stremio-type, catalogus-id, filter) per lijst. Een gemengde lijst (overall) komt er ook in films en series."""
    service, category = chart_id.split(".", 1)
    base = f"nl_{service}_{category}".replace(".", "_")
    if category.startswith("movies"):
        return [("movie", base, "movie")]
    if category.startswith("series") or category.startswith("kids-tv"):
        return [("series", base, "series")]
    if category.startswith("kids-movies"):
        return [("movie", base, "movie")]
    return [("all", base, "all"), ("movie", f"{base}_movies", "movie"), ("series", f"{base}_series", "series")]


def label(chart_id: str, kind: str) -> str:
    service, category = chart_id.split(".", 1)
    svc = SERVICE_NAMES.get(service, service)
    what = {"movie": "films", "series": "series"}.get(kind, "")
    if category.startswith("kids"):
        what = f"kids {what}".strip()
    return f"Top 10 {svc}{' · ' + what if what else ''} (NL, verbeterd)"


def build(data: dict, corrections: list[dict]) -> tuple[dict[str, dict], dict]:
    files: dict[str, dict] = {}
    manifest_catalogs = []
    applied = []
    for chart in data.get("charts", []):
        chart_id = chart.get("catalog_id", "")
        if "." not in chart_id:
            continue
        items: list[dict] = []
        seen = set()
        for e in sorted(chart.get("entries", []), key=lambda x: x.get("rank", 99)):
            ref, used = apply_corrections(chart_id, e, corrections)
            if not ref or ref in seen:
                continue
            seen.add(ref)
            if used:
                applied.append({"chart": chart_id, "rank": e.get("rank"), "title": e.get("title"), "correction": used})
            items.append(meta_item(ref, e.get("title", "")))
        for stype, cid, flt in catalog_files(chart_id):
            metas = items if flt == "all" else [m for m in items if m["type"] == flt]
            files[f"catalog/{stype}/{cid}.json"] = {"metas": metas}
            manifest_catalogs.append({"type": stype, "id": cid, "name": label(chart_id, flt)})
    meta = {"crawlerDate": data.get("date"), "crawlerScrapedAt": data.get("scraped_at_utc"), "applied": applied}
    files["manifest.json"] = {
        "id": "nl.nuvio.top10",
        "version": "1.0.0",
        "name": "Nuvio Top 10 NL (verbeterd)",
        "description": "Nederlandse Top 10 per dienst uit fp-crawler, met correcties voor naamgenoten. Gemaakt door Nuvio Familie Studio.",
        "resources": ["catalog"],
        "types": ["movie", "series", "all"],
        "idPrefixes": ["tmdb:"],
        "catalogs": manifest_catalogs,
    }
    return files, meta


def parse_scraped(value) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def main() -> int:
    corrections = load_corrections(ROOT / "corrections.json")
    try:
        if len(sys.argv) > 1:
            data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        else:
            with urllib.request.urlopen(urllib.request.Request(CRAWLER_URL, headers={"User-Agent": "nuvio-tiles-top10"}), timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # netwerkfout: bestaande lijsten laten staan
        print(f"Crawler niet op te halen ({exc}); niets veranderd.")
        return 0
    charts = [c for c in data.get("charts", []) if c.get("entries")]
    if len(charts) < 5:
        print(f"Crawler gaf maar {len(charts)} gevulde lijsten; niets veranderd.")
        return 0

    old_meta_path = ROOT / "meta.json"
    if old_meta_path.exists():
        old = json.loads(old_meta_path.read_text(encoding="utf-8"))
        prev, new = parse_scraped(old.get("crawlerScrapedAt")), parse_scraped(data.get("scraped_at_utc"))
        if prev and new and new < prev:
            print("Crawler-data is ouder dan wat er al staat; niets veranderd.")
            return 0

    files, meta = build(data, corrections)
    changed = False
    for rel, content in files.items():
        p = ROOT / rel
        text = json.dumps(content, ensure_ascii=False, indent=1) + "\n"
        if not p.exists() or p.read_text(encoding="utf-8") != text:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
            changed = True
    if changed or not old_meta_path.exists():
        meta["generatedAt"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        old_meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(files) - 1} catalogi, {len(meta['applied'])} correcties toegepast, gewijzigd: {changed}")
    for a in meta["applied"]:
        print(f"  {a['chart']} #{a['rank']} {a['title']}: {a['correction']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
