# EDA Agent

A small web app for exploratory data analysis. Upload a tabular file, inspect
its profile, ask a question about the data, and download a Markdown report.

The backend is built with FastAPI, Pydantic, LangChain, and LangGraph. The
frontend is plain HTML, CSS, and JavaScript, so there is no separate build step.

## What it does

- Reads CSV, TSV, Excel, JSON, and Parquet files.
- Profiles each column: type, missing values, unique values, examples, numeric
  summary, outliers, and common categories.
- Generates interactive overview charts with Plotly.
- Sends a question through a LangGraph workflow: plan, write pandas code, run
  the code, and explain the output.
- Shows the result table, charts, generated code, and execution steps.
- Builds a downloadable Markdown report from the profile and the analysis.

## How the agent works

```text
question
   |
   v
 plan  ->  write pandas code  ->  execute in a child process
                                      |
                              error?  +---- retry once
                                      |
                                      v
                                   explain
```

The profile is generated once at upload time. The agent receives a compact
version of that profile, so it does not have to inspect the whole file before
planning. Generated code runs in a separate Python process with a timeout.

Gemini is used for planning, code generation, and the final explanation when it
is configured. If it is not available, a small local analyst handles common
questions such as missing values, correlations, outliers, groups, and trends.

## Project layout

```text
app/
  main.py             FastAPI app and static frontend
  api.py              HTTP routes
  config.py           Settings
  models.py           Pydantic models
  profiling.py        Dataset profile and overview charts
  store.py            File-based dataset storage
  report.py           Markdown report builder
  agent/
    graph.py          LangGraph workflow
    prompts.py        Prompts for the three model calls
    gemini.py         Gemini model setup
    local.py          Local fallback analyst
    code_runner.py    Validation and subprocess execution
    worker.py         Child process that runs the pandas code
frontend/
  index.html
  styles.css
  app.js
sample_data/
  ecommerce_customers.csv
scripts/
  generate_sample_data.py
tests/
vercel.json
```

## Run locally

Python 3.11 or 3.12 is recommended.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Copy the environment file and add your Gemini key if you have one:

```powershell
Copy-Item .env.example .env
```

Start the app:

```powershell
uvicorn app.main:app --reload --port 8000
```

Open <http://127.0.0.1:8000>. The API documentation is at
<http://127.0.0.1:8000/docs>.

Click **Use sample data** to load the included e-commerce dataset.

## Deploy on Render

1. Push this repository to GitHub.
2. In Render: **New → Blueprint**, select the repository, and apply
   [`render.yaml`](render.yaml).
3. Add `GEMINI_API_KEY` in **Environment** if you want model-backed answers.
   Without it the local analyst still answers common questions.
4. Wait for the build. The app is served at the Render URL; `/docs` exposes the
   API.

The free instance has 512 MB RAM and sleeps after inactivity, so the first
request after a cold start takes a few seconds. Its filesystem is ephemeral:
uploaded datasets disappear on redeploy. Use the **Use sample data** button to
get started quickly.

## Deploy on Vercel

The app already has a static frontend (`frontend/`) and a FastAPI backend, so it
can be imported into Vercel without build settings.

1. Push this repository to GitHub.
2. In Vercel: **Add New → Project → Import Git Repository**, select the
   repository and press **Deploy**.
3. In **Settings → Environment Variables** add:
   - `GEMINI_API_KEY` — your Gemini API key (Production).
   - `VERCEL_SUPPORT_LARGE_FUNCTIONS` — `1` (Production).
   Then open **Deployments → Redeploy** so the new variables reach the function.
4. Open the generated `*.vercel.app` URL. `/docs` exposes the API.

### Enable natural-language answers

The Gemini integration is already implemented; adding `GEMINI_API_KEY` is the
only step needed to switch from template findings to conversational answers.
With the key present, Gemini plans the analysis, writes the pandas code, and
explains the verified output in plain language. The API response reports
`mode: "gemini"`; without a key it reports `mode: "local"`.

The key stays server-side:

- It is read only by the FastAPI process through `Settings`. It is never sent
  to the browser, embedded in the JavaScript bundle, or returned by any route.
  `GET /api/health` exposes only `{ "gemini": true|false }`.
- Keep it out of git. `.env` is ignored by both `.gitignore` and
  `.vercelignore`; use `.env.example` as the template with an empty value.
- Vercel stores environment variables encrypted and injects them only into the
  function runtime. Add the key for the Production environment (and Preview if
  you use preview deployments), then redeploy.
- Restrict the key to the Generative Language API and set a budget/quota in
  Google AI Studio or Google Cloud. Because the ask endpoint is public, a quota
  cap is the simplest protection against unexpected usage; add per-IP rate
  limiting if the app is widely shared.
- If the key is missing, invalid, rate-limited, or Gemini is unreachable, the
  agent falls back to the local analyst and the UI labels the answer
  **Local analysis**, so the app keeps working.

`vercel.json` uses Vercel's `services` model: one `eda-agent` service runs the
FastAPI app (`entrypoint: app.main:app`) and a catch-all rewrite sends every
request to it. No framework preset or build command is needed in the dashboard.

Before the first deploy, add `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` in **Settings →
Environment Variables**. The service installs the full `requirements.txt`
(pandas, matplotlib, seaborn, LangChain, LangGraph), and this flag lets that
scientific stack fit in one function bundle.

Serverless behaviour:

- When `VERCEL` is set, datasets and Matplotlib caches move to `/tmp`, because
  the rest of the filesystem is read-only.
- `/tmp` is per invocation, so state cannot be shared between requests. The
  bundled demo is recreated on demand under the stable id `d3f0d3f0d3f0`; call
  `POST /api/datasets/demo` (the **Use sample data** button) and it works in any
  invocation.
- The dashboard keeps your uploaded file in the browser and re-sends it to
  `/api/stateless/profile`, `/api/stateless/ask` and `/api/stateless/report`.
  Each endpoint uploads, profiles or analyses, and responds within a single
  invocation, so hosted uploads do not require a persistent disk.
- Request bodies are capped at about 4.5 MB. Keep hosted uploads small. The
  bundled sample is enough to exercise the full flow.
- Locally and on Render, the stateful `/api/datasets/...` routes remain the
  default and datasets persist on disk.

Example of the hosted upload flow:

```powershell
curl.exe -F "file=@sample_data/ecommerce_customers.csv" `
  https://<your-app>.vercel.app/api/stateless/profile
```

## Configuration

| Variable | Default | Description |
| --- | --- | --- |
| `GEMINI_API_KEY` | empty | Server-side Gemini key; enables natural-language answers. |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | Gemini model name. |
| `DATA_DIR` | `data` | Dataset and chart storage. |
| `ANALYSIS_TIMEOUT` | `45` | Code execution timeout in seconds. |
| `MAX_RETRIES` | `1` | Retry count after a failed script. |

The browser never receives the Gemini key. It is only read by the backend.

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Health check. |
| `GET` | `/api/datasets` | List uploaded datasets. |
| `POST` | `/api/datasets` | Upload a dataset (`file` form field). |
| `POST` | `/api/datasets/demo` | Load the included sample dataset. |
| `GET` | `/api/datasets/{id}` | Dataset metadata. |
| `GET` | `/api/datasets/{id}/profile` | Full profile and charts. |
| `GET` | `/api/datasets/{id}/preview` | Preview rows. |
| `POST` | `/api/datasets/{id}/ask` | Ask a question. |
| `POST` | `/api/datasets/{id}/report` | Generate a Markdown report. |
| `DELETE` | `/api/datasets/{id}` | Delete a dataset. |
| `POST` | `/api/stateless/profile` | Upload, profile and preview in one request. |
| `POST` | `/api/stateless/ask` | Upload a file and ask a question in one request. |
| `POST` | `/api/stateless/report` | Upload a file and build the report in one request. |

Example:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/api/datasets" `
  -F "file=@sample_data/ecommerce_customers.csv"

curl.exe -X POST "http://127.0.0.1:8000/api/datasets/<id>/ask" `
  -H "Content-Type: application/json" `
  -d "{\"question\":\"Which columns have missing values?\"}"
```

## Tests

```powershell
pytest
```

The tests cover profiling, code validation, subprocess execution, the API, and
the LangGraph path with a fake structured model.

## Notes

- Generated code is untrusted. Imports and direct file access are blocked, and
  the code runs in a separate process with a timeout. This is suitable for a
  local demo, not a hardened public sandbox.
- Uploads are streamed to disk, so there is no fixed file-size or row limit
  locally. Hosted Vercel requests are capped at about 4.5 MB.
- Uploaded datasets are stored as CSV under `data/datasets/<id>/`.
- Overview charts are returned as Plotly JSON and rendered by the browser.
- Agent charts are PNG files stored under the dataset's analysis folder.
