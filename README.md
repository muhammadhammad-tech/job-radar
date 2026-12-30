# Job radar

A small daily pipeline that finds **new working-student jobs** in Germany, scores each one against my profile, and sends me only the ones worth reading.

I built it for my own job search (MSc Web and Data Science, Universität Koblenz): checking job boards by hand every day took time, and most results were full-time roles, internships I can't take, or roles that need native-level German.

## What it does

```
GitHub Actions (every morning)
   │
   ├─ fetch   Bundesagentur für Arbeit Jobsuche API  (Werkstudent searches around Koblenz, Bonn, Cologne + remote)
   │          Arbeitnow job board API                (English-friendly jobs in Germany)
   │
   ├─ clean   de-duplicate (same job on two sources or re-posted), skip jobs seen on earlier days, skip jobs older than 14 days
   │
   ├─ filter  must be a student job; drop internships, theses, senior roles, mandatory internships, security clearance
   │
   ├─ score   field fit · skills I have · language (German required = penalty) · distance from Koblenz · remote
   │
   └─ report  ranked Markdown table → saved in results/, posted as a GitHub issue (GitHub emails it to me)
```

Every point in the score comes with a reason, so the report shows *why* a job ranks where it does, for example:

> Working Student Software Development: Software Dev +6; skills python, docker, git, google cloud +2; English job +3; Bonn/Cologne/Mainz area +2; remote/hybrid +3

## Data sources (no scraping)

| Source | Access | Why |
| --- | --- | --- |
| [Bundesagentur für Arbeit Jobsuche API](https://github.com/bundesAPI/jobsuche-api) | public client id, documented by the bundesAPI project | largest job database in Germany; many job-board ads are mirrored there |
| [Arbeitnow API](https://www.arbeitnow.com/blog/job-board-api) | free, no key | jobs from company applicant-tracking systems, many in English |

Big job boards (StepStone, Indeed, LinkedIn) forbid scraping in their terms, so they are not used.

## Change what it looks for

Everything is in [`config.yaml`](config.yaml): search terms, locations and radius, keywords per field, the skills list, words that mean "German required", and all the weights. Terms match whole words; a `*` at the end matches any ending (`daten*` matches *Datenanalyse*).

## Run it

```bash
pip install -r requirements.txt
python -m pytest -q                          # 12 tests on saved sample data
python -m radar.main --offline tests/fixtures   # try it without internet
python -m radar.main --days 7                # live run, look back a week
```

On GitHub it runs by itself every morning. To run it now: **Actions → Daily job radar → Run workflow**.

## Files

| Path | What |
| --- | --- |
| `radar/sources.py` | API clients, retries, turning each source into one `Job` format |
| `radar/score.py` | filters and scoring, with a reason for every point |
| `radar/text.py` | HTML cleaning, whole-word matching, a simple English/German guess |
| `radar/main.py` | de-duplication, the run, the report |
| `data/seen.json` | jobs already seen (so each day shows only new ones) |
| `data/matches.csv` | every match ever reported |
| `results/` | one Markdown report per day, plus `latest.md` |

## Limits

- The Bundesagentur search results carry no job text, so the full ad is fetched for up to 80 jobs a day; the rest are scored on title and place only.
- The language check reads keywords and common words; an ad that says nothing about German is marked "unclear".
