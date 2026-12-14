import os
import re
import json
import time
import html
import hashlib
from datetime import datetime, timezone
import requests
from google import genai
from google.genai import types

# Cambia in True dopo aver verificato che il primo test funziona (usa solo 2 chiamate/giorno: NL e BE)
ENABLE_ADZUNA = False

# Parole chiave per pre-filtrare i ruoli prima di mandarli a Gemini
ROLE_HINTS = [
    "analyst", "strategy", "operations", "ops", "governance",
    "transformation", "product", "finops", "pricing", "process",
    "business", "consultant", "project", "program", "risk", "data"
]

# Parole chiave geografiche per Benelux / Europa
BENELUX_LOCATIONS = [
    "netherlands", "nederland", "amsterdam", "rotterdam", "utrecht",
    "eindhoven", "hague", "den haag", "delft", "leiden", "groningen",
    "belgium", "belgie", "belgië", "brussels", "bruxelles", "antwerp",
    "antwerpen", "ghent", "gent", "leuven", "luxembourg", "remote", "europe", "emea"
]

# Aziende tech/fintech/scale-up in NL e Benelux con feed pubblici
GREENHOUSE_COMPANIES = [
    "adyen", "mollie", "picnic", "catawiki", "miro", "elastic",
    "backbase", "bunq", "uber", "collibra", "stripe", "wise",
    "channable", "fourthline", "ohpen", "datadog"
]

LEVER_COMPANIES = [
    "sendcloud", "bynder", "testgorilla", "remote", "deel"
]

ASHBY_COMPANIES = [
    "linear", "notion", "posthog", "synthesia", "mistral"
]


def clean_html(raw_text: str) -> str:
    if not raw_text:
        return ""
    text = html.unescape(raw_text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:2500]


def make_id(title: str, company: str, url: str) -> str:
    key = f"{title.lower().strip()}|{company.lower().strip()}|{url.strip()}"
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:12]


def is_relevant_role(title: str) -> bool:
    t = title.lower()
    return any(hint in t for hint in ROLE_HINTS)


def is_benelux_location(location: str) -> bool:
    if not location:
        return False
    loc = location.lower()
    return any(place in loc for place in BENELUX_LOCATIONS)


def fetch_greenhouse() -> list[dict]:
    jobs = []
    for board in GREENHOUSE_COMPANIES:
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200:
                continue
            data = r.json().get("jobs", [])
            for item in data:
                title = item.get("title", "")
                loc = (item.get("location") or {}).get("name", "")
                if is_relevant_role(title) and is_benelux_location(loc):
                    jobs.append({
                        "title": title,
                        "company": board.capitalize(),
                        "location": loc,
                        "source": f"Greenhouse ({board.capitalize()})",
                        "url": item.get("absolute_url", ""),
                        "description": clean_html(item.get("content", ""))
                    })
        except Exception as e:
            print(f"[Greenhouse {board}] Errore: {e}")
    return jobs


def fetch_lever() -> list[dict]:
    jobs = []
    for company in LEVER_COMPANIES:
        url = f"https://api.lever.co/v0/postings/{company}?mode=json"
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200:
                continue
            for item in r.json():
                title = item.get("text", "")
                loc = (item.get("categories") or {}).get("location", "")
                if is_relevant_role(title) and is_benelux_location(loc):
                    jobs.append({
                        "title": title,
                        "company": company.capitalize(),
                        "location": loc,
                        "source": f"Lever ({company.capitalize()})",
                        "url": item.get("hostedUrl", ""),
                        "description": clean_html(item.get("descriptionPlain", ""))
                    })
        except Exception as e:
            print(f"[Lever {company}] Errore: {e}")
    return jobs


def fetch_ashby() -> list[dict]:
    jobs = []
    for company in ASHBY_COMPANIES:
        url = f"https://api.ashbyhq.com/posting-api/job-board/{company}"
        try:
            r = requests.get(url, timeout=15)
            if r.status_code != 200:
                continue
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                loc = item.get("location", "")
                if is_relevant_role(title) and is_benelux_location(loc):
                    jobs.append({
                        "title": title,
                        "company": company.capitalize(),
                        "location": loc,
                        "source": f"Ashby ({company.capitalize()})",
                        "url": item.get("jobUrl", ""),
                        "description": clean_html(item.get("descriptionPlain", ""))
                    })
        except Exception as e:
            print(f"[Ashby {company}] Errore: {e}")
    return jobs


def fetch_arbeitnow() -> list[dict]:
    jobs = []
    try:
        r = requests.get("https://www.arbeitnow.com/api/job-board-api", timeout=20)
        if r.status_code == 200:
            for item in r.json().get("data", []):
                title = item.get("title", "")
                loc = item.get("location", "")
                if is_relevant_role(title) and is_benelux_location(loc):
                    jobs.append({
                        "title": title,
                        "company": item.get("company_name", "Unknown"),
                        "location": loc,
                        "source": "Arbeitnow",
                        "url": item.get("url", ""),
                        "description": clean_html(item.get("description", ""))
                    })
    except Exception as e:
        print(f"[Arbeitnow] Errore: {e}")
    return jobs


def fetch_jooble() -> list[dict]:
    api_key = os.environ.get("JOOBLE_API_KEY", "").strip()
    if not api_key:
        print("[Jooble] Chiave mancante, salto.")
        return []

    jobs = []
    endpoint = f"https://jooble.org/api/{api_key}"
    query_str = "Strategy Analyst OR Business Analyst OR Operations Analyst OR FinOps OR Governance"

    for country in ["Netherlands", "Belgium", "Luxembourg"]:
        try:
            payload = {"keywords": query_str, "location": country}
            r = requests.post(endpoint, json=payload, timeout=20)
            if r.status_code != 200:
                print(f"[Jooble {country}] Status {r.status_code}")
                continue
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                if not is_relevant_role(title):
                    continue
                origin = item.get("source", "")
                source_label = f"Jooble ({origin})" if origin else "Jooble"
                jobs.append({
                    "title": clean_html(title),
                    "company": item.get("company", "Azienda riservata"),
                    "location": item.get("location", country),
                    "source": source_label,
                    "url": item.get("link", ""),
                    "description": clean_html(item.get("snippet", ""))
                })
        except Exception as e:
            print(f"[Jooble {country}] Errore: {e}")
    return jobs


def fetch_adzuna() -> list[dict]:
    if not ENABLE_ADZUNA:
        print("[Adzuna] Disattivato per test (ENABLE_ADZUNA=False).")
        return []

    app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()
    if not app_id or not app_key:
        print("[Adzuna] Credenziali mancanti, salto.")
        return []

    jobs = []
    what_or = "Strategy Analyst Business Analyst Operations FinOps Governance Transformation"
    for country_code, country_name in [("nl", "Netherlands"), ("be", "Belgium")]:
        url = f"https://api.adzuna.com/v1/api/jobs/{country_code}/search/1"
        params = {
            "app_id": app_id,
            "app_key": app_key,
            "results_per_page": 50,
            "what_or": what_or,
            "content-type": "application/json"
        }
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.status_code != 200:
                print(f"[Adzuna {country_code}] Status {r.status_code}")
                continue
            for item in r.json().get("results", []):
                title = item.get("title", "")
                if not is_relevant_role(title):
                    continue
                company = (item.get("company") or {}).get("display_name", "Unknown")
                loc = (item.get("location") or {}).get("display_name", country_name)
                jobs.append({
                    "title": clean_html(title),
                    "company": company,
                    "location": loc,
                    "source": f"Adzuna ({country_code.upper()})",
                    "url": item.get("redirect_url", ""),
                    "description": clean_html(item.get("description", ""))
                })
        except Exception as e:
            print(f"[Adzuna {country_code}] Errore: {e}")
    return jobs


def deduplicate(raw_jobs: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for job in raw_jobs:
        if not job.get("url"):
            continue
        norm_key = re.sub(r"[^a-z0-9]", "", f"{job['title'].lower()}{job['company'].lower()}")
        if norm_key in seen:
            continue
        seen.add(norm_key)
        job["id"] = make_id(job["title"], job["company"], job["url"])
        unique.append(job)
    return unique


def score_with_gemini(jobs: list[dict], profile: dict) -> list[dict]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not jobs:
        return jobs

    client = genai.Client(api_key=api_key)
    scored_jobs = []
    batch_size = 15

    for i in range(0, len(jobs), batch_size):
        batch = jobs[i:i + batch_size]
        compact_batch = [
            {
                "index": idx,
                "title": j["title"],
                "company": j["company"],
                "location": j["location"],
                "description": j["description"][:900]
            }
            for idx, j in enumerate(batch)
        ]

        prompt = f"""
You are a career matching assistant. Evaluate these job postings against the candidate profile.

CANDIDATE SUMMARY:
{profile['candidate_summary']}

HARD EXCLUSIONS (set keep=false if violated):
{json.dumps(profile['hard_exclusions'])}

JOBS TO EVALUATE:
{json.dumps(compact_batch)}

Return a JSON list with one object per job using this exact schema:
[
  {{
    "index": 0,
    "keep": true,
    "score": 85,
    "country": "NL",
    "reason": "Short 1-sentence reason in Italian explaining why it fits or why it was excluded"
  }}
]
Use country codes: "NL" (Netherlands), "BE" (Belgium), "LU" (Luxembourg), or "EU" (Remote/Other).
Set keep=false if the job requires fluent Dutch or French, is overly senior (>5 years), or is unrelated to business/strategy/operations/tech analysis.
"""
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1
                )
            )
            results = json.loads(response.text)
            res_map = {r["index"]: r for r in results if isinstance(r, dict) and "index" in r}

            for idx, job in enumerate(batch):
                verdict = res_map.get(idx)
                if verdict and verdict.get("keep") and verdict.get("score", 0) >= 60:
                    scored_jobs.append({
                        "id": job["id"],
                        "title": job["title"],
                        "company": job["company"],
                        "location": job["location"],
                        "country": verdict.get("country", "NL"),
                        "source": job["source"],
                        "url": job["url"],
                        "score": int(verdict.get("score", 70)),
                        "reason": verdict.get("reason", "")
                    })
        except Exception as e:
            print(f"[Gemini batch {i}] Errore: {e}")
            # Fallback: conserva comunque gli annunci se un batch fallisce
            for job in batch:
                scored_jobs.append({
                    "id": job["id"],
                    "title": job["title"],
                    "company": job["company"],
                    "location": job["location"],
                    "country": "NL",
                    "source": job["source"],
                    "url": job["url"],
                    "score": 65,
                    "reason": "Da verificare manualmente."
                })
        time.sleep(2)

    scored_jobs.sort(key=lambda x: x["score"], reverse=True)
    return scored_jobs


def main():
    with open("profile.json", "r", encoding="utf-8") as f:
        profile = json.load(f)

    raw_jobs = []
    raw_jobs.extend(fetch_greenhouse())
    raw_jobs.extend(fetch_lever())
    raw_jobs.extend(fetch_ashby())
    raw_jobs.extend(fetch_arbeitnow())
    raw_jobs.extend(fetch_jooble())
    raw_jobs.extend(fetch_adzuna())

    print(f"Offerte grezze raccolte: {len(raw_jobs)}")
    unique_jobs = deduplicate(raw_jobs)
    print(f"Offerte uniche pre-filtrate: {len(unique_jobs)}")

    # Limita a max 90 offerte per esecuzione per restare comodamente nel piano gratuito Gemini
    final_jobs = score_with_gemini(unique_jobs[:90], profile)
    print(f"Offerte compatibili selezionate: {len(final_jobs)}")

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_count": len(final_jobs),
        "jobs": final_jobs
    }

    with open("jobs.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
