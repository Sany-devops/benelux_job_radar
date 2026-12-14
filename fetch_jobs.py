import os
import re
import json
import time
import html
import hashlib
from collections import defaultdict
from datetime import datetime, timezone
import requests
from google import genai
from google.genai import types

# Attivo: usa solo 2 chiamate al giorno (1 per NL e 1 per BE)
ENABLE_ADZUNA = True

# Parole chiave per ruoli target (entry / junior / associate / mid-level)
ROLE_HINTS = [
    "analyst", "strategy", "strategist", "operations", "ops", "governance",
    "transformation", "product operations", "finops", "pricing",
    "process", "business", "consultant", "project", "program",
    "pmo", "specialist", "associate", "coordinator", "trainee", "graduate", "planner"
]

# Parole bloccate a monte nel titolo (elimina posizioni senior/executive)
SENIOR_BLOCKLIST = re.compile(
    r"\b(head of|director|vp|vice president|chief|principal|staff|senior|sr|lead|team lead|group|executive|expert)\b",
    re.IGNORECASE
)

# Località Benelux ammesse
BENELUX_LOCATIONS = [
    "netherlands", "nederland", "amsterdam", "rotterdam", "utrecht",
    "eindhoven", "hague", "den haag", "delft", "leiden", "groningen", "haarlem", "tilburg", "breda", "almere",
    "belgium", "belgie", "belgië", "brussels", "bruxelles", "antwerp",
    "antwerpen", "ghent", "gent", "leuven", "mechelen", "luxembourg"
]

# Località extra-Benelux / USA da escludere sempre
EXCLUDED_LOCATIONS = [
    "united states", "usa", "u.s.", "us-", "remote - us", "remote (us)",
    "north america", "americas", "canada", "toronto", "vancouver",
    "new york", "san francisco", "austin", "seattle", "boston", "chicago", "los angeles",
    "united kingdom", "uk", "london", "manchester", "dublin", "ireland",
    "india", "bengaluru", "bangalore", "singapore", "australia", "sydney", "brazil", "tokyo"
]

GREENHOUSE_COMPANIES = [
    "adyen", "mollie", "picnic", "catawiki", "miro", "elastic",
    "backbase", "bunq", "collibra", "channable", "fourthline",
    "ohpen", "bird", "lightspeed", "deliveroo", "framer",
    "booking", "justeattakeaway", "tiqets", "studocu", "weaviate", "datadog"
]

LEVER_COMPANIES = [
    "sendcloud", "bynder", "testgorilla", "temper", "floryn",
    "otrium", "payconiq", "bitvavo", "swapfiets", "helloprint",
    "personio", "pleo", "spendesk", "klarna"
]

ASHBY_COMPANIES = [
    "posthog", "synthesia", "linear", "deel", "remote",
    "vanta", "clay", "attio", "lovable", "huggingface"
]

# Startup e scale-up olandesi/Benelux su Recruitee
RECRUITEE_COMPANIES = [
    "homerun", "lepaya", "equalture", "storyteq", "trengo",
    "channelengine", "productpine", "dyflexis", "roamler", "shypple",
    "quatt", "tibber", "polarsteps", "parkbee", "mywheels",
    "snappcar", "housinganywhere", "buienradar", "impraise", "zerocopy"
]

# Grandi aziende tech e corporate NL/Benelux su SmartRecruiters
SMARTRECRUITERS_COMPANIES = [
    "bol", "coolblue", "ing", "abnamro", "rabobank", "philips",
    "asml", "heineken", "tomtom", "exact", "visma", "klm"
]


def clean_html(raw_text: str) -> str:
    if not raw_text:
        return ""
    text = html.unescape(raw_text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:2200]


def make_id(title: str, company: str, url: str) -> str:
    key = f"{title.lower().strip()}|{company.lower().strip()}|{url.strip()}"
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:12]


def is_valid_role(title: str) -> bool:
    t = title.lower()
    if SENIOR_BLOCKLIST.search(t):
        return False
    if "manager" in t and not any(k in t for k in ["junior", "associate", "assistant", "trainee", "graduate"]):
        return False
    return any(hint in t for hint in ROLE_HINTS)


def is_valid_location(location: str) -> bool:
    if not location:
        return False
    loc = location.lower()
    if any(bad in loc for bad in EXCLUDED_LOCATIONS):
        return False
    if any(place in loc for place in BENELUX_LOCATIONS):
        return True
    if "remote" in loc and any(eu in loc for eu in ["europe", "emea", "eu"]):
        return True
    return False


def detect_country(location: str) -> str:
    loc = (location or "").lower()
    if any(k in loc for k in ["belgium", "belgie", "belgië", "brussels", "bruxelles", "antwerp", "antwerpen", "ghent", "gent", "leuven", "mechelen"]):
        return "BE"
    if "luxembourg" in loc:
        return "LU"
    if any(k in loc for k in ["netherlands", "nederland", "amsterdam", "rotterdam", "utrecht", "eindhoven", "hague", "den haag", "delft", "leiden", "groningen", "haarlem", "tilburg", "breda", "almere"]):
        return "NL"
    return "EU"


def fetch_greenhouse() -> list[dict]:
    jobs = []
    for board in GREENHOUSE_COMPANIES:
        url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true"
        try:
            r = requests.get(url, timeout=12)
            if r.status_code != 200:
                continue
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                loc = (item.get("location") or {}).get("name", "")
                if is_valid_role(title) and is_valid_location(loc):
                    jobs.append({
                        "title": title,
                        "company": board.capitalize(),
                        "location": loc,
                        "country": detect_country(loc),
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
            r = requests.get(url, timeout=12)
            if r.status_code != 200:
                continue
            for item in r.json():
                title = item.get("text", "")
                loc = (item.get("categories") or {}).get("location", "")
                if is_valid_role(title) and is_valid_location(loc):
                    jobs.append({
                        "title": title,
                        "company": company.capitalize(),
                        "location": loc,
                        "country": detect_country(loc),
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
            r = requests.get(url, timeout=12)
            if r.status_code != 200:
                continue
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                loc = item.get("location", "")
                if is_valid_role(title) and is_valid_location(loc):
                    jobs.append({
                        "title": title,
                        "company": company.capitalize(),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": f"Ashby ({company.capitalize()})",
                        "url": item.get("jobUrl", ""),
                        "description": clean_html(item.get("descriptionPlain", ""))
                    })
        except Exception as e:
            print(f"[Ashby {company}] Errore: {e}")
    return jobs


def fetch_recruitee() -> list[dict]:
    jobs = []
    for company in RECRUITEE_COMPANIES:
        url = f"https://{company}.recruitee.com/api/offers/"
        try:
            r = requests.get(url, timeout=12)
            if r.status_code != 200:
                continue
            for item in r.json().get("offers", []):
                title = item.get("title", "")
                loc = item.get("location", "") or item.get("country", "")
                if is_valid_role(title) and is_valid_location(loc):
                    jobs.append({
                        "title": title,
                        "company": company.capitalize(),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": f"Recruitee ({company.capitalize()})",
                        "url": item.get("careers_url", ""),
                        "description": clean_html(item.get("description", ""))
                    })
        except Exception as e:
            print(f"[Recruitee {company}] Errore: {e}")
    return jobs


def fetch_smartrecruiters() -> list[dict]:
    jobs = []
    country_map = {"nl": "Netherlands", "be": "Belgium", "lu": "Luxembourg"}
    for company in SMARTRECRUITERS_COMPANIES:
        url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100"
        try:
            r = requests.get(url, timeout=12)
            if r.status_code != 200:
                continue
            for item in r.json().get("content", []):
                title = item.get("name", "")
                loc_obj = item.get("location") or {}
                c_code = (loc_obj.get("country") or "").lower()
                city = loc_obj.get("city", "")
                country_full = country_map.get(c_code, c_code)
                loc = f"{city}, {country_full}".strip(", ")
                if is_valid_role(title) and is_valid_location(loc):
                    job_id = item.get("id", "")
                    jobs.append({
                        "title": title,
                        "company": company.upper() if len(company) <= 4 else company.capitalize(),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": f"SmartRecruiters ({company.capitalize()})",
                        "url": f"https://jobs.smartrecruiters.com/{company}/{job_id}",
                        "description": f"{title} at {company} in {loc}."
                    })
        except Exception as e:
            print(f"[SmartRecruiters {company}] Errore: {e}")
    return jobs


def fetch_arbeitnow() -> list[dict]:
    jobs = []
    for page in [1, 2, 3]:
        try:
            r = requests.get(f"https://www.arbeitnow.com/api/job-board-api?page={page}", timeout=15)
            if r.status_code != 200:
                break
            for item in r.json().get("data", []):
                title = item.get("title", "")
                loc = item.get("location", "")
                if is_valid_role(title) and is_valid_location(loc):
                    jobs.append({
                        "title": title,
                        "company": item.get("company_name", "Unknown"),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": "Arbeitnow",
                        "url": item.get("url", ""),
                        "description": clean_html(item.get("description", ""))
                    })
        except Exception as e:
            print(f"[Arbeitnow p.{page}] Errore: {e}")
    return jobs


def fetch_european_startup_apis() -> list[dict]:
    jobs = []
    # 1. Himalayas (startup & tech roles)
    try:
        r = requests.get("https://himalayas.app/jobs/api?limit=100", timeout=15)
        if r.status_code == 200:
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                restrictions = item.get("locationRestrictions") or []
                loc = ", ".join(restrictions) if isinstance(restrictions, list) else str(restrictions)
                if not loc:
                    loc = "Remote - Europe"
                if is_valid_role(title) and is_valid_location(loc):
                    jobs.append({
                        "title": title,
                        "company": item.get("companyName", "Startup"),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": "Himalayas",
                        "url": item.get("applicationLink") or item.get("guid", ""),
                        "description": clean_html(item.get("description", ""))
                    })
    except Exception as e:
        print(f"[Himalayas] Errore: {e}")

    # 2. Jobicy (Europe remote/hybrid)
    try:
        r = requests.get("https://jobicy.com/api/v2/remote-jobs?count=50&geo=europe", timeout=15)
        if r.status_code == 200:
            for item in r.json().get("jobs", []):
                title = clean_html(item.get("jobTitle", ""))
                loc = item.get("jobGeo", "Europe")
                if is_valid_role(title) and is_valid_location(f"Remote - {loc}"):
                    jobs.append({
                        "title": title,
                        "company": item.get("companyName", "Company"),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": "Jobicy (EU)",
                        "url": item.get("url", ""),
                        "description": clean_html(item.get("jobDescription", ""))
                    })
    except Exception as e:
        print(f"[Jobicy] Errore: {e}")

    # 3. Remotive (Europe/EMEA)
    try:
        r = requests.get("https://remotive.com/api/remote-jobs?limit=100", timeout=15)
        if r.status_code == 200:
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                loc = item.get("candidate_required_location", "")
                if is_valid_role(title) and is_valid_location(f"Remote - {loc}"):
                    jobs.append({
                        "title": title,
                        "company": item.get("company_name", "Company"),
                        "location": loc,
                        "country": detect_country(loc),
                        "source": "Remotive",
                        "url": item.get("url", ""),
                        "description": clean_html(item.get("description", ""))
                    })
    except Exception as e:
        print(f"[Remotive] Errore: {e}")

    return jobs


def fetch_jooble() -> list[dict]:
    api_key = os.environ.get("JOOBLE_API_KEY", "").strip()
    if not api_key:
        print("[Jooble] Chiave mancante, salto.")
        return []

    jobs = []
    endpoint = f"https://jooble.org/api/{api_key}"
    query_str = "Strategy Analyst OR Business Analyst OR Operations Analyst OR FinOps OR Governance"

    for country_name, code in [("Netherlands", "NL"), ("Belgium", "BE"), ("Luxembourg", "LU")]:
        try:
            payload = {"keywords": query_str, "location": country_name}
            r = requests.post(endpoint, json=payload, timeout=20)
            if r.status_code != 200:
                print(f"[Jooble {country_name}] Status {r.status_code}")
                continue
            for item in r.json().get("jobs", []):
                title = clean_html(item.get("title", ""))
                loc = item.get("location", country_name)
                if not is_valid_role(title):
                    continue
                if any(bad in loc.lower() for bad in EXCLUDED_LOCATIONS):
                    continue
                origin = item.get("source", "")
                source_label = f"Jooble ({origin})" if origin else "Jooble"
                jobs.append({
                    "title": title,
                    "company": item.get("company", "Azienda riservata"),
                    "location": loc,
                    "country": code,
                    "source": source_label,
                    "url": item.get("link", ""),
                    "description": clean_html(item.get("snippet", ""))
                })
        except Exception as e:
            print(f"[Jooble {country_name}] Errore: {e}")
    return jobs


def fetch_adzuna() -> list[dict]:
    if not ENABLE_ADZUNA:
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
                title = clean_html(item.get("title", ""))
                if not is_valid_role(title):
                    continue
                company = (item.get("company") or {}).get("display_name", "Unknown")
                loc = (item.get("location") or {}).get("display_name", country_name)
                jobs.append({
                    "title": title,
                    "company": company,
                    "location": loc,
                    "country": country_code.upper(),
                    "source": f"Adzuna ({country_code.upper()})",
                    "url": item.get("redirect_url", ""),
                    "description": clean_html(item.get("description", ""))
                })
        except Exception as e:
            print(f"[Adzuna {country_code}] Errore: {e}")
    return jobs


def deduplicate_and_balance(raw_jobs: list[dict], target_pool: int = 240, max_per_company: int = 10) -> list[dict]:
    seen = set()
    company_counts = defaultdict(int)
    by_source = defaultdict(list)

    for job in raw_jobs:
        if not job.get("url"):
            continue
        norm_key = re.sub(r"[^a-z0-9]", "", f"{job['title'].lower()}{job['company'].lower()}")
        if norm_key in seen:
            continue
        comp_key = re.sub(r"[^a-z0-9]", "", job["company"].lower()) or "unknown"
        if company_counts[comp_key] >= max_per_company:
            continue

        seen.add(norm_key)
        company_counts[comp_key] += 1
        job["id"] = make_id(job["title"], job["company"], job["url"])
        by_source[job["source"]].append(job)

    # Distribuisce le offerte a rotazione tra tutte le fonti e startup
    balanced = []
    sources = list(by_source.keys())
    idx = 0
    while len(balanced) < target_pool and sources:
        active_sources = []
        for src in sources:
            if idx < len(by_source[src]):
                balanced.append(by_source[src][idx])
                active_sources.append(src)
                if len(balanced) >= target_pool:
                    break
        sources = active_sources
        idx += 1

    return balanced


def resolve_gemini_model(client) -> str:
    discovered = []
    try:
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "")
            low = name.lower()
            if "gemini" in low and "flash" in low:
                if not any(skip in low for skip in ["image", "audio", "tts", "thinking"]):
                    discovered.append(name)
    except Exception as e:
        print(f"[Gemini list models] Errore: {e}")

    priority = [
        "gemini-2.5-flash",
        "gemini-2.0-flash",
        "gemini-2.0-flash-001",
        "gemini-flash-latest",
        "gemini-1.5-flash",
        "gemini-1.5-flash-latest"
    ]
    candidates = []
    for p in priority:
        for d in discovered:
            if (d == p or d.startswith(p)) and d not in candidates:
                candidates.append(d)
    for d in discovered:
        if d not in candidates:
            candidates.append(d)
    for p in priority:
        if p not in candidates:
            candidates.append(p)

    for model_name in candidates:
        try:
            ping = client.models.generate_content(
                model=model_name,
                contents="Reply OK",
                config=types.GenerateContentConfig(max_output_tokens=5, temperature=0.0)
            )
            if ping and ping.text:
                print(f"[Gemini] Modello attivo trovato: {model_name}")
                return model_name
        except Exception as e:
            print(f"[Gemini ping {model_name}] Non disponibile: {str(e)[:70]}")

    return "gemini-2.0-flash"


def score_with_gemini(jobs: list[dict], profile: dict) -> list[dict]:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not jobs:
        print("[Gemini] Chiave API assente o nessun annuncio da valutare.")
        return jobs

    client = genai.Client(api_key=api_key)
    active_model = resolve_gemini_model(client)
    scored_jobs = []
    batch_size = 20

    for i in range(0, len(jobs), batch_size):
        batch = jobs[i:i + batch_size]
        compact_batch = [
            {
                "index": idx,
                "title": j["title"],
                "company": j["company"],
                "location": j["location"],
                "description": j["description"][:800]
            }
            for idx, j in enumerate(batch)
        ]

        prompt = f"""
You are a career matching assistant. Evaluate these junior/mid-level job postings against the candidate profile (0-3 years of experience).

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
    "reason": "Breve frase in italiano (max 15 parole) sul perché il ruolo è adatto al profilo."
  }}
]
Set keep=false if the role requires fluent Dutch or French, requires >4 years of experience, is located outside Europe/Benelux, or is completely unrelated to business/strategy/operations/tech/finance analysis.
"""
        success = False
        last_error = ""
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=active_model,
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
                    if verdict and verdict.get("keep") and verdict.get("score", 0) >= 55:
                        scored_jobs.append({
                            "id": job["id"],
                            "title": job["title"],
                            "company": job["company"],
                            "location": job["location"],
                            "country": job["country"],
                            "source": job["source"],
                            "url": job["url"],
                            "score": int(verdict.get("score", 70)),
                            "reason": verdict.get("reason", "")
                        })
                success = True
                break
            except Exception as e:
                last_error = str(e)
                print(f"[Gemini batch {i} tentativo {attempt + 1}] Errore: {last_error}")
                time.sleep(15)

        if not success:
            for job in batch:
                scored_jobs.append({
                    "id": job["id"],
                    "title": job["title"],
                    "company": job["company"],
                    "location": job["location"],
                    "country": job["country"],
                    "source": job["source"],
                    "url": job["url"],
                    "score": 65,
                    "reason": f"Pre-filtrato junior/mid (AI: {last_error[:45]})"
                })
        time.sleep(4)

    scored_jobs.sort(key=lambda x: x["score"], reverse=True)
    return scored_jobs[:150]


def main():
    with open("profile.json", "r", encoding="utf-8") as f:
        profile = json.load(f)

    raw_jobs = []
    raw_jobs.extend(fetch_greenhouse())
    raw_jobs.extend(fetch_lever())
    raw_jobs.extend(fetch_ashby())
    raw_jobs.extend(fetch_recruitee())
    raw_jobs.extend(fetch_smartrecruiters())
    raw_jobs.extend(fetch_arbeitnow())
    raw_jobs.extend(fetch_european_startup_apis())
    raw_jobs.extend(fetch_jooble())
    raw_jobs.extend(fetch_adzuna())

    print(f"Offerte junior/mid Benelux raccolte: {len(raw_jobs)}")
    balanced_jobs = deduplicate_and_balance(raw_jobs, target_pool=240, max_per_company=10)
    print(f"Offerte bilanciate inviate a Gemini: {len(balanced_jobs)}")

    final_jobs = score_with_gemini(balanced_jobs, profile)
    print(f"Offerte finali salvate (max 150): {len(final_jobs)}")

    output = {
        "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total_count": len(final_jobs),
        "jobs": final_jobs
    }

    with open("jobs.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
