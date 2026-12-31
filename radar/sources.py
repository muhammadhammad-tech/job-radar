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


# What each source answered in this run, saved to data/source_status.json for checking
STATUS: dict[str, dict] = {}


def _note(name: str, **kw) -> None:
    STATUS.setdefault(name, {}).update(kw)


def _get(session: requests.Session, url: str, name: str = "", **kw) -> dict | None:
    for attempt in range(3):
        try:
            r = session.get(url, timeout=30, **kw)
            if name:
                _note(name, last_http=r.status_code, last_url=r.url[:200])
            if r.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            if r.status_code in (401, 403, 404):
                if name:
                    _note(name, error_body=r.text[:300])
                return None          # retrying will not help
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            log.warning("GET %s failed (%s), try %d", url, e, attempt + 1)
            if name:
                _note(name, error=str(e)[:300])
            time.sleep(2 * (attempt + 1))
    return None


# ---------- Bundesagentur für Arbeit ----------

def _yes(value) -> bool:
    return value is True or str(value).strip().lower() in ("true", "ja", "1")


def _ba_place(item: dict) -> str:
    """v6: stellenlokationen[].adresse, with region and country in capitals. v4: arbeitsort."""
    places = item.get("stellenlokationen") or []
    if places:
        a = (places[0] or {}).get("adresse") or {}
        land = str(a.get("land") or "").title()
        parts = [a.get("ort"), str(a.get("region") or "").title(),
                 land if land not in ("", "Deutschland") else ""]
    else:
        a = item.get("arbeitsort") or (item.get("arbeitsorte") or [{}])[0] or {}
        parts = [a.get("ort"), a.get("region")]
    return ", ".join(p for p in parts if p)


def ba_job_from_item(item: dict) -> Job | None:
    """Works for v6 search answers (autumn 2026) and the older v4 field names."""
    refnr = item.get("refnr") or item.get("referenznummer")
    if not refnr:
        return None
    company = item.get("firma") or item.get("arbeitgeber") or item.get("arbeitgeberName") or ""
    if isinstance(company, dict):
        company = company.get("name") or ""
    posted = str(item.get("datumErsteVeroeffentlichung") or item.get("aktuelleVeroeffentlichungsdatum")
                 or item.get("veroeffentlichungsdatum") or "")[:10]
    url = item.get("externeURL") or item.get("externeUrl") or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
    return Job(
        id=f"ba:{refnr}",
        source="Bundesagentur",
        title=item.get("stellenangebotsTitel") or item.get("titel") or item.get("beruf") or "",
        company=company,
        location=_ba_place(item),
        url=url,
        posted=posted,
        remote=_yes(item.get("homeofficemoeglich")),
        extra={"refnr": refnr, "ba_page": f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"},
    )


BA_SEARCH_PATHS = ["pc/v6/jobs", "pc/v4/jobs"]   # v4 has answered 403 since autumn 2026
_ba_path: list[str] = []   # the first path that answered, reused for the rest of the run


def _ba_items(data: dict | None) -> list[dict]:
    if not data:
        return []
    for key in ("ergebnisliste", "stellenangebote", "jobs", "ergebnisse", "content"):
        if isinstance(data.get(key), list):
            return data[key]
    return []


def fetch_ba(session: requests.Session, query: str, days: int, wo: str | None = None,
             umkreis: int | None = None, pages: int = 2) -> list[Job]:
    jobs: list[Job] = []
    for page in range(1, pages + 1):
        params = {"was": query, "veroeffentlichtseit": days, "angebotsart": 1,
                  "page": page, "size": 50, "pav": "false"}
        if wo:
            params["wo"] = wo
            params["umkreis"] = umkreis or 25
        paths = _ba_path or BA_SEARCH_PATHS
        data, items = None, []
        for path in paths:
            data = _get(session, f"{BA_BASE}/{path}", name="bundesagentur", params=params, headers=BA_HEADERS)
            items = _ba_items(data)
            if data is not None:
                if not _ba_path:
                    _ba_path.append(path)
                    _note("bundesagentur", path=path, keys=sorted(data.keys())[:10])
                break
        if page == 1 and (data or {}).get("maxErgebnisse") and not items:
            _note("bundesagentur", warning="jobs were found but not read: the answer format may have changed")
        _note("bundesagentur", items=STATUS.get("bundesagentur", {}).get("items", 0) + len(items))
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
    data = _get(session, f"{BA_BASE}/pc/v4/jobdetails/{code}", name="ba_details", headers=BA_HEADERS)
    if data:
        job.description = data.get("stellenangebotsBeschreibung") or data.get("stellenbeschreibung") or ""
        if _yes(data.get("arbeitszeitHeimarbeit")) or _yes(data.get("homeofficemoeglich")) or "heim" in str(data.get("arbeitszeitmodelle", "")).lower():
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
        data = _get(session, ARBEITNOW, name="arbeitnow", params={"page": page})
        items = (data or {}).get("data") or []
        fresh = [i for i in items if (i.get("created_at") or 0) >= cutoff]
        jobs += [j for j in map(arbeitnow_job_from_item, fresh) if j]
        _note("arbeitnow", items=len(jobs))
        # sorted newest first: stop once a page reaches older jobs
        if len(fresh) < len(items) or not (data or {}).get("links", {}).get("next"):
            break
        time.sleep(1)
    return jobs
