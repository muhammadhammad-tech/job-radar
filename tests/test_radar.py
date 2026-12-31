from pathlib import Path

import pytest

from radar.main import collect_offline, load_cfg, norm_key, run
from radar.score import score
from radar.sources import Job
from radar.text import found, has, language

FIX = Path(__file__).parent / "fixtures"
CFG = load_cfg()


def job(title, desc="", location="Köln", company="X GmbH", remote=False):
    return Job(id=title, source="test", title=title, company=company, location=location,
               url="https://example.com", posted="2026-12-29", description=desc, remote=remote)


EN = ("We are looking for a working student to join our team. You will work with our data and "
      "build tools in Python and SQL. English is our working language and you will be part of "
      "a friendly team with many people from all over the world in our office.")


def test_word_matching():
    assert has("werkstudent ki (m/w/d)", "ki")
    assert not has("kirche", "ki")
    assert has("datenanalyse", "daten*")
    assert not has("international team", "intern")
    assert found("pflichtpraktikum erforderlich", ["pflichtpraktikum"]) == ["pflichtpraktikum"]


def test_language_guess():
    assert language(EN.lower()) == "en"
    assert language("kurz") == "?"


@pytest.mark.parametrize("title,desc,why", [
    ("Werkstudent Projektmanagement", "Pflichtpraktikum im Rahmen des Studiums", "pflichtpraktikum"),
    ("Werkstudent IT", "Projekte für die Bundeswehr", "bundeswehr"),
    ("Werkstudent / Praktikant Data Science", "Werkstudent oder Praktikum", "title: praktik"),
    ("Senior Werkstudent Data", "", "title: senior"),
    ("Data Engineer", "Full time role", "not a student job"),
])
def test_hard_filters(title, desc, why):
    r = score(job(title, desc), CFG)
    assert not r.keep and r.dropped_because == why


def test_german_required_is_penalised_but_kept():
    r = score(job("Werkstudent Data Analytics", "Sehr gute Deutschkenntnisse erforderlich."), CFG)
    assert r.keep and r.german == "required"
    assert any("German required" in x for x in r.reasons)


def test_english_remote_job_beats_german_onsite():
    en = score(job("Working Student Data & AI", EN, location="Berlin", remote=True), CFG)
    de = score(job("Werkstudent Data", "Verhandlungssicheres Deutsch.", location="Hamburg"), CFG)
    assert en.score > de.score
    assert en.german == "english job"


def test_near_koblenz_bonus():
    near = score(job("Werkstudent IT-Support", location="Koblenz"), CFG)
    far = score(job("Werkstudent IT-Support", location="Hamburg"), CFG)
    assert near.score - far.score == 4   # +3 near, and no -1 for far on-site


def test_same_job_twice_has_same_key():
    a = job("Werkstudent (m/w/d) Data & KI", company="Muster GmbH")
    b = job("Werkstudent Data & KI", company="Muster")
    assert norm_key(a) == norm_key(b)


def test_offline_run_end_to_end(tmp_path):
    jobs = collect_offline(FIX)
    res = run(CFG, jobs, today="2026-12-30", data_dir=tmp_path / "d", results_dir=tmp_path / "r")
    titles = [r.job.title for r in res]
    assert titles[0] == "Working Student Software Development (m/f/d)"
    assert "Werkstudent Verkauf (m/w/d)" not in titles
    assert "Working Student Data" not in titles                 # 40 days old
    assert titles.count("Werkstudent (m/w/d) Data Analytics & KI") == 1   # duplicate removed
    assert (tmp_path / "r" / "latest.md").exists()

    # a second run on the same data reports nothing new
    again = run(CFG, collect_offline(FIX), today="2026-12-31",
                data_dir=tmp_path / "d", results_dir=tmp_path / "r")
    assert again == []


# ---- cases from the first live run (30 Dec 2026) ----

def test_student_word_only_in_ad_text_is_not_enough():
    r = score(job("Customer Success Manager (m/w/d)", EN + " We also hire working students."), CFG)
    assert not r.keep and r.dropped_because == "not a student job"


def test_student_in_job_type_counts():
    j = job("Operations Assistant", EN)
    j.extra["job_types"] = ["Werkstudent"]
    assert score(j, CFG).keep


@pytest.mark.parametrize("place,url", [
    ("Amsterdam, Noord-Holland, Nederland", "https://www.arbeitnow.nl/jobs/x"),
    ("Utrecht, Netherlands", "https://www.arbeitnow.com/jobs/x"),
    ("Wien", "https://www.arbeitnow.com/jobs/x"),
])
def test_outside_germany_dropped(place, url):
    j = job("Working Student Data Analytics", EN, location=place)
    j.url = url
    r = score(j, CFG)
    assert not r.keep and r.dropped_because == "outside Germany"


def test_business_development_is_not_software():
    r = score(job("Werkstudent Business Development Marketing", EN), CFG)
    assert "Software Dev" not in r.fields


def test_trainee_dropped():
    r = score(job("Werkstudent / Trainee Event & Marketing", EN), CFG)
    assert not r.keep
