"""Daily job radar: fetch new Werkstudent jobs, score them, report the best new ones.

Usage:
    python -m radar.main              # live run (needs internet)
    python -m radar.main --days 7     # look back 7 days
    python -m radar.main --offline tests/fixtures   # run on saved sample data
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests
import yaml

from .score import Result, score
from .sources import (STATUS, Job, arbeitnow_job_from_item, ba_job_from_item, fetch_arbeitnow,
                      fetch_ba, fetch_ba_details)
from .text import clean, found

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("radar")


def load_cfg(path: Path = ROOT / "config.yaml") -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def norm_key(job: Job) -> str:
    """Same job posted twice (or on two sources) -> same key."""
    t = re.sub(r"\(.*?\)|[^a-z0-9äöüß ]", " ", clean(job.title))
    c = re.sub(r"\b(gmbh|ag|se|kg|co|mbh|ug|e ?v)\b|[^a-z0-9äöüß ]", " ", clean(job.company))
    return " ".join(t.split()) + "|" + " ".join(c.split())


def load_seen(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def load_skip_companies(path: Path) -> list[str]:
    if not path.exists():
        return []
    return [l.strip().lower() for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")]


def collect_live(cfg: dict, days: int) -> list[Job]:
    s = cfg["search"]
    session = requests.Session()
    jobs: list[Job] = []
    for q in s["ba_queries"]:
        for loc in s["ba_locations"]:
            jobs += fetch_ba(session, q, days, wo=loc["wo"], umkreis=loc["umkreis"])
            time.sleep(0.3)
    for q in s["ba_germany_queries"]:
        jobs += fetch_ba(session, q, days, pages=6)
    log.info("Bundesagentur: %d results", len(jobs))
    an = fetch_arbeitnow(session, days)
    log.info("Arbeitnow: %d fresh jobs", len(an))
    return jobs + an


def collect_offline(folder: Path) -> list[Job]:
    jobs: list[Job] = []
    ba = folder / "ba_search.json"
    if ba.exists():
        jobs += [j for j in map(ba_job_from_item, json.loads(ba.read_text())["stellenangebote"]) if j]
        details = folder / "ba_details.json"
        if details.exists():
            d = json.loads(details.read_text())
            for j in jobs:
                j.description = d.get(j.extra["refnr"], "")
    an = folder / "arbeitnow.json"
    if an.exists():
        jobs += [j for j in map(arbeitnow_job_from_item, json.loads(an.read_text())["data"]) if j]
    return jobs


def report(results: list[Result], today: str, dropped: dict[str, int], total: int) -> str:
    lines = [f"# Job radar – {today}", "",
             f"**{len(results)} new matches** out of {total} new jobs checked "
             f"(Bundesagentur für Arbeit + [Arbeitnow](https://www.arbeitnow.com)).", ""]
    if results:
        lines += ["| Score | Job | Company | Place | German | Field | Posted |",
                  "| ---: | --- | --- | --- | --- | --- | --- |"]
        for r in results:
            j = r.job
            title = j.title.replace("|", "/")
            lines.append(f"| {r.score:g} | [{title}]({j.url}) | {j.company.replace('|', '/')} | "
                         f"{j.location or '–'}{' · remote' if j.remote else ''} | {r.german} | "
                         f"{', '.join(r.fields) or '–'} | {j.posted or '–'} |")
        lines += ["", "<details><summary>Why each job scored what it did</summary>", ""]
        for r in results:
            lines.append(f"- **{r.job.title}** ({r.job.company}): {'; '.join(r.reasons)}")
        lines += ["", "</details>"]
    if dropped:
        top = sorted(dropped.items(), key=lambda kv: -kv[1])[:8]
        lines += ["", "Filtered out: " + ", ".join(f"{k} ({v})" for k, v in top) + "."]
    lines += ["", "_German column: 'required' = asks for fluent/C1 German; 'english job' = written in "
              "English or says German is optional; 'unclear' = check the ad._"]
    return "\n".join(lines) + "\n"


def too_old(job: Job, today: str, max_age: int) -> bool:
    if not job.posted:
        return False
    try:
        return (date.fromisoformat(today) - date.fromisoformat(job.posted[:10])).days > max_age
    except ValueError:
        return False


def run(cfg: dict, jobs: list[Job], fetch_details=None, today: str | None = None,
        data_dir: Path = ROOT / "data", results_dir: Path = ROOT / "results") -> list[Result]:
    s = cfg["search"]
    today = today or date.today().isoformat()
    seen = load_seen(data_dir / "seen.json")
    skip = load_skip_companies(data_dir / "skip_companies.txt")

    # de-duplicate within this run and against earlier runs
    fresh: dict[str, Job] = {}
    for j in jobs:
        k = norm_key(j)
        if j.id in seen or k in seen or k in fresh:
            continue
        if too_old(j, today, s.get("max_age_days", 14)):
            continue
        if any(c and c in clean(j.company) for c in skip):
            continue
        fresh[k] = j
    log.info("%d new jobs after de-duplication", len(fresh))

    # quick title check before opening job pages (saves requests)
    def plausible(j: Job) -> bool:
        t = clean(j.title)
        return bool(found(t, cfg["student_terms"])) and not found(t, cfg["title_excludes"])

    candidates = [j for j in fresh.values() if plausible(j)]
    if fetch_details:
        need = [j for j in candidates if j.id.startswith("ba:") and not j.description][: s["max_details"]]
        for j in need:
            fetch_details(j)
            time.sleep(0.3)

    results, dropped = [], {}
    for j in fresh.values():
        r = score(j, cfg)
        if not r.keep:
            dropped[r.dropped_because] = dropped.get(r.dropped_because, 0) + 1
        elif r.score >= s["min_score"]:
            results.append(r)
        else:
            dropped["low score"] = dropped.get("low score", 0) + 1
    results.sort(key=lambda r: r.job.posted or "", reverse=True)   # newest first...
    results.sort(key=lambda r: r.score, reverse=True)              # ...within each score
    results = results[: s["max_report"]]

    # remember everything we looked at, so tomorrow shows only new jobs
    for k, j in fresh.items():
        seen[k] = today
        seen[j.id] = today
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "seen.json").write_text(json.dumps(seen, indent=0, ensure_ascii=False, sort_keys=True))

    results_dir.mkdir(parents=True, exist_ok=True)
    md = report(results, today, dropped, len(fresh))
    (results_dir / "latest.md").write_text(md, encoding="utf-8")
    (results_dir / f"{today}.md").write_text(md, encoding="utf-8")
    new_file = not (data_dir / "matches.csv").exists()
    with open(data_dir / "matches.csv", "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["date_found", "score", "title", "company", "location", "remote", "german",
                        "fields", "posted", "source", "url"])
        for r in results:
            j = r.job
            w.writerow([today, r.score, j.title, j.company, j.location, j.remote, r.german,
                        "; ".join(r.fields), j.posted, j.source, j.url])
    (results_dir / "count.txt").write_text(str(len(results)))
    return results


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int)
    ap.add_argument("--offline", type=Path, help="folder with sample JSON instead of live APIs")
    a = ap.parse_args(argv)
    cfg = load_cfg()
    first_run = not (ROOT / "data" / "seen.json").exists()
    days = a.days or (cfg["search"]["days_first_run"] if first_run else cfg["search"]["days_daily"])
    if a.offline:
        jobs, details = collect_offline(a.offline), None
    else:
        session = requests.Session()
        jobs, details = collect_live(cfg, days), (lambda j: fetch_ba_details(session, j))
    results = run(cfg, jobs, fetch_details=details)
    if not a.offline:
        (ROOT / "data" / "source_status.json").write_text(json.dumps(STATUS, indent=2, ensure_ascii=False))
        log.info("Source status: %s", json.dumps(STATUS, ensure_ascii=False))
    print(f"{len(results)} new matches. Report: results/latest.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
