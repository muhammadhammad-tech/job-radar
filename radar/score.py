"""Score a job against the profile in config.yaml.

Every point comes with a reason, so the report shows why a job ranked where it did.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .sources import Job
from .text import clean, found, has, language


@dataclass
class Result:
    job: Job
    keep: bool
    score: float = 0.0
    fields: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    dropped_because: str = ""
    german: str = "?"          # "required", "plus/unknown", "english job"


def score(job: Job, cfg: dict) -> Result:
    title = clean(job.title)
    desc = clean(job.description)
    place = clean(job.location)
    everything = f"{title} {desc} {place} {clean(' '.join(job.extra.get('tags', [])))} " \
                 f"{clean(' '.join(job.extra.get('job_types', [])))}"

    # 1. Hard filters
    kind = f"{title} {clean(' '.join(job.extra.get('job_types', [])))}"
    if not found(kind, cfg["student_terms"]):          # title or job type, not just the ad text
        return Result(job, False, dropped_because="not a student job")
    if found(f"{place} {clean(job.url)}", cfg.get("outside_germany", [])):
        return Result(job, False, dropped_because="outside Germany")
    hit = found(title, cfg["title_excludes"])
    if hit:
        return Result(job, False, dropped_because=f"title: {hit[0]}")
    hit = found(everything, cfg["hard_excludes"])
    if hit:
        return Result(job, False, dropped_because=hit[0])

    r = Result(job, True)

    # 2. Field fit: a field counts if the title names it, or the ad names 3+ of its keywords
    for name, terms in cfg["fields"].items():
        t, d = found(title, terms), found(desc, terms)
        if not t and len(d) < 3:
            continue
        pts = min(3 * len(t) + min(len(d), 3), 6)
        if pts >= 2:
            r.fields.append(name)
            r.score += pts
            r.reasons.append(f"{name} +{pts}")
    if not r.fields:
        r.score -= 3
        r.reasons.append("no target field -3")

    # 3. Skills he has
    skills = found(desc, cfg["skills"])
    if skills:
        pts = min(0.5 * len(skills), 3)
        r.score += pts
        r.reasons.append(f"skills {', '.join(skills[:5])} +{pts:g}")

    # 4. Language
    lang = language(desc)
    german_req = found(everything, cfg["german_required"])
    english_ok = found(everything, cfg["english_friendly"])
    if german_req:
        r.german = "required"
        r.score -= 4
        r.reasons.append(f"German required ({german_req[0]}) -4")
    elif lang == "en" or english_ok:
        r.german = "english job"
        r.score += 3
        r.reasons.append("English job +3")
    else:
        r.german = "unclear"
        if lang == "de":
            r.score -= 1
            r.reasons.append("German text -1")

    # 5. Location
    loc = cfg["locations"]
    remote = job.remote or bool(found(everything, loc["remote_terms"]))
    if found(place, loc["near"]):
        r.score += 3
        r.reasons.append("near Koblenz +3")
    elif found(place, loc["reachable"]):
        r.score += 2
        r.reasons.append("Bonn/Cologne/Mainz area +2")
    if remote:
        r.score += 3
        r.reasons.append("remote/hybrid +3")
    if not remote and not found(place, loc["near"] + loc["reachable"]):
        r.score -= 1
        r.reasons.append("far, on-site -1")

    r.score = round(r.score, 1)
    return r
