"""Job sources with official, free APIs (no scraping).

- Bundesagentur für Arbeit Jobsuche API (public client id, documented by bundesAPI)
- Arbeitnow job board API (free, no key)
"""
from __future__ import annotations

import base64
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

import requests

log = logging.getLogger(__name__)

BA_BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
BA_HEADERS = {"X-API-Key": "jobboerse-jobsuche", "User-Agent": "job-radar (personal job search)"}
ARBEITNOW = "https://www.arbeitnow.com/api/job-board-api"


@dataclass
class Job:
    id: str
    source: str
    title: str
    company: str
    location: str
    url: str
    posted: str = ""           # ISO date
    description: str = ""      # plain or HTML text
    remote: bool = False
    extra: dict = field(default_factory=dict)


def _get(session: requests.Session, url: str, **kw) -> dict | None:
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30, **kw)
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            log.warning("GET %s failed (%s), try %d", url, e, attempt + 1)
            time.sleep(2 * (attempt + 1))
    return None


# ---------- Bundesagentur für Arbeit ----------

def ba_job_from_item(item: dict) -> Job | None:
    refnr = item.get("refnr") or item.get("referenznummer")
    if not refnr:
        return None
    place = item.get("arbeitsort") or {}
    location = ", ".join(x for x in [place.get("ort"), place.get("region")] if x)
    url = item.get("externeUrl") or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
    return Job(
        id=f"ba:{refnr}",
        source="Bundesagentur",
        title=item.get("titel") or item.get("beruf") or "",
        company=item.get("arbeitgeber") or "",
        location=location,
        url=url,
        posted=(item.get("aktuelleVeroeffentlichungsdatum") or "")[:10],
        extra={"refnr": refnr, "ba_page": f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"},
    )


def fetch_ba(session: requests.Session, query: str, days: int, wo: str | None = None,
             umkreis: int | None = None, home_office: bool = False, pages: int = 2) -> list[Job]:
    jobs: list[Job] = []
    for page in range(1, pages + 1):
        params = {"was": query, "veroeffentlichtseit": days, "angebotsart": 1,
                  "page": page, "size": 50, "pav": "false"}
        if wo:
            params["wo"] = wo
            params["umkreis"] = umkreis or 25
        if home_office:
            params["arbeitszeit"] = "ho"
        data = _get(session, f"{BA_BASE}/pc/v4/jobs", params=params, headers=BA_HEADERS)
        items = (data or {}).get("stellenangebote") or []
        jobs += [j for j in map(ba_job_from_item, items) if j]
        if len(items) < 50:
            break
        time.sleep(0.5)
    return jobs


def fetch_ba_details(session: requests.Session, job: Job) -> None:
    """Fill in the full job text (title search results carry none)."""
    refnr = job.extra.get("refnr")
    if not refnr:
        return
    code = base64.b64encode(refnr.encode()).decode()
    data = _get(session, f"{BA_BASE}/pc/v4/jobdetails/{code}", headers=BA_HEADERS)
    if data:
        job.description = data.get("stellenangebotsBeschreibung") or data.get("stellenbeschreibung") or ""
        if data.get("arbeitszeitHeimarbeit") or "heim" in str(data.get("arbeitszeitmodelle", "")).lower():
            job.remote = True


# ---------- Arbeitnow ----------

def arbeitnow_job_from_item(item: dict) -> Job | None:
    slug = item.get("slug")
    if not slug:
        return None
    ts = item.get("created_at")
    posted = datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat() if ts else ""
    return Job(
        id=f"arbeitnow:{slug}",
        source="Arbeitnow",
        title=item.get("title") or "",
        company=item.get("company_name") or "",
        location=item.get("location") or "",
        url=item.get("url") or "",
        posted=posted,
        description=item.get("description") or "",
        remote=bool(item.get("remote")),
        extra={"tags": item.get("tags") or [], "job_types": item.get("job_types") or []},
    )


def fetch_arbeitnow(session: requests.Session, days: int, max_pages: int = 5) -> list[Job]:
    cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
    jobs: list[Job] = []
    for page in range(1, max_pages + 1):
        data = _get(session, ARBEITNOW, params={"page": page})
        items = (data or {}).get("data") or []
        fresh = [i for i in items if (i.get("created_at") or 0) >= cutoff]
        jobs += [j for j in map(arbeitnow_job_from_item, fresh) if j]
        # sorted newest first: stop once a page reaches older jobs
        if len(fresh) < len(items) or not (data or {}).get("links", {}).get("next"):
            break
        time.sleep(1)
    return jobs
