# trialmap demo app

Researcher-friendly web UI for the trialmap SDK — search trials, resolve drug codes,
build company pipelines and pull real-world evidence without writing any Python.

## Run with Docker (recommended)

From the **repo root**:

```bash
docker compose -f app/docker-compose.yml up --build
```

Then open **http://localhost:8501**.

The drug-resolution cache and search history persist in Docker named volumes between restarts.

## Run locally (without Docker)

Requires Python 3.10+.

```bash
# 1. Install trialmap
pip install "trialmap[pandas]"       # or: pip install -e ".[pandas]" from repo root

# 2. Install demo deps
cd app/demo
pip install -r requirements.txt

# 3. Run
streamlit run app.py
```

## Optional API keys

Free keys raise rate limits significantly:

| Key | Sign up | Used by |
|-----|---------|---------|
| `OPENFDA_API_KEY` | https://open.fda.gov/apis/authentication/ | Real-World Evidence page |
| `NCBI_API_KEY` | https://www.ncbi.nlm.nih.gov/account/ | PubMed counts |

Pass them as environment variables or enter them in the app sidebar.

## Pages

| Page | What it does |
|------|-------------|
| Search Trials | Query ClinicalTrials.gov by condition, sponsor or keyword |
| Resolve Drugs | Map drug codes/names to canonical INNs |
| Company Pipeline | Build a company × asset pipeline table |
| Real-World Evidence | FDA approvals, FAERS adverse events, PubMed counts |

## Data persistence

- **Drug resolution cache** — SQLite at `~/.cache/trialmap/` (hits 180 days, misses 30 days).
  In Docker: mounted as a named volume.
- **Search history** — SQLite at `~/.local/share/trialmap/demo.db` (or `$DEMO_DB_PATH`).
  In Docker: mounted as a named volume at `/data/demo.db`.
