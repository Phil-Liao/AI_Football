# AI_Football

A Premier League match dashboard focused on fixtures, predictions, scores, and model performance.

**Live demo:** [touchline.streamlit.app](https://touchline.streamlit.app/)

## MVP

**The MVP is just the dashboard.**

The dashboard reads bundled local CSV files and presents the existing Premier
League fixtures, predictions, scores, and model performance. It starts without
a `.env` file or API credentials.

Live fixture refresh, AI-generated predictions, scheduling, Google Sheets sync,
and automated cloud deployment are not part of the MVP. They are optional
integrations or future work beyond the dashboard.

## The Problem

Football fans and fantasy players often rely on intuition or fragmented information to predict match outcomes. AI_Football aims to give an English Premier League match an automated second opinion, preserve each model's prediction, and score it against the actual result so that model performance can be compared over time.

## How It Works

The MVP is a Streamlit dashboard that loads bundled data from local CSV files.
It visualizes fixtures, saved predictions, final outcomes, and scores. It does
not require an external API or a background service.

### MVP diagram

The MVP dashboard flow is shown below.

![AI_Football MVP diagram](System_Diagram.drawio.svg)

### Original system diagram (not AI generated)

The original, hand-created system diagram is preserved below for historical
reference.

![AI_Football original system diagram](System_Diagram.original.drawio.svg)

The MVP data flow is:

1. `Code/app.py` starts the Streamlit dashboard.
2. The dashboard reads `Code/data.csv`, `Code/predictions.csv`, and
   `Code/scores.csv`.
3. pandas and Altair turn the local records into tables and charts.

The additional refresh, prediction, scoring, scheduling, storage, and Sheets
code is optional supporting functionality for a later version, not a required
part of the MVP.

## Tech Stack

- **Language:** Python 3
- **Dashboard:** Streamlit
- **Data and charting:** pandas, Altair
- **MVP data source:** Bundled local CSV files
- **Later integrations:** APScheduler, requests, python-dotenv, Google Gen AI SDK,
  [FootballData.io](https://footballdata.io/), Google Sheets, and live deployment

## Setup and Run

### 1. Prerequisites

Install Python 3.10 or newer and `git`. API credentials are optional: the
dashboard runs from the bundled local CSV files without a `.env` file.

### 2. Clone the repository

```bash
git clone https://github.com/Phil-Liao/AI_Football.git
cd AI_Football
```

### 3. Create a virtual environment

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Windows:

```powershell
py -m venv .venv
.venv\Scripts\activate
```

### 4. Install dependencies

From the repository root:

```bash
python -m pip install --upgrade pip
python -m pip install -r Code/requirements.txt
```

### 5. (Optional) Configure API credentials

No `.env` file or environment variables are needed to launch the MVP. The
dashboard immediately displays the fixtures and saved predictions in
`Code/data.csv`, `Code/predictions.csv`, and `Code/scores.csv`, and continues
using local CSV storage.

To enable live fixture refreshes and AI predictions, create `Code/.env` from
the included template:

macOS/Linux:

```bash
cp Code/.env.example Code/.env
```

Windows PowerShell:

```powershell
Copy-Item Code/.env.example Code/.env
```

Set only the credentials for the services you want to use:

```dotenv
GOOGLE_API_KEY=your_google_ai_api_key
GOOGLE_API_KEY2=your_second_google_ai_api_key
OPEN_ROUTER_KEY=your_openrouter_api_key
OPEN_ROUTER_KEY2=your_second_openrouter_api_key
FOOTBALLDATAIO_KEY=your_footballdata_io_api_key
GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/service-account.json
```

`FOOTBALLDATAIO_KEY` enables **Refresh fixtures**. The prediction providers
need their corresponding Google or OpenRouter key to generate predictions.
Without those keys, the dashboard still loads and displays local data; refresh
and prediction features that call those services are unavailable.

`GOOGLE_SERVICE_ACCOUNT_JSON` can be the path to the service-account JSON
file, or the complete JSON object itself. Keep `Code/.env` and the service
account key private; `.env` is ignored by Git.

When `GOOGLE_SERVICE_ACCOUNT_JSON` is configured, the app reads and writes
`data.csv`, `predictions.csv`, and `scores.csv` in the existing Google
spreadsheet named `touchline`. Each CSV uses a worksheet tab named after its
file (`data`, `predictions`, or `scores`). On first access, an empty worksheet
is seeded from its local CSV.

Local CSV writes are immediate. Google Sheets writes are buffered for up to
five seconds, coalesced by worksheet, and sent in a single batch request;
pending writes are flushed before the app reads from Sheets. If both copies
changed since their last sync, the most recently modified copy wins. This is
not continuous bidirectional sync. Worksheet metadata is cached for the life
of the app process, and worksheet reads are cached for 10 seconds; edits made
directly in Sheets can take up to 10 seconds to appear in the app. A graceful
app shutdown also flushes pending writes. Share the spreadsheet with the
service account's `client_email` as an editor, and enable both the Google
Sheets API and Google Drive API in the service account's Google Cloud project.
Without `GOOGLE_SERVICE_ACCOUNT_JSON`, the app uses local CSV files only.

### 6. Start the dashboard

```bash
streamlit run Code/app.py
```

Open the local URL printed by Streamlit, usually `http://localhost:8501`. The app loads existing CSV data immediately. Use **Refresh fixtures** to retrieve yesterday's and tomorrow's Premier League matches, or use **Predict missing** to generate and store predictions that do not already exist.

These refresh and prediction controls are optional integrations beyond the MVP.
They only work when the related credentials are configured. The MVP itself
works without them and displays the bundled CSV data.

### Example input and output

Input to the prediction provider:

```text
Kickoff: 2026-11-21 15:00:00
Home team: Aston Villa
Away team: Sunderland
```

A valid model response is a short exact outcome:

```text
Draw
```

The response is stored in `Code/predictions.csv` in a row similar to:

```csv
match_id,match_date,home_team,away_team,model,prediction,prompt_version,status
740533379,2026-11-21 15:00:00,Aston Villa,Sunderland,gemma-4-26b-a4b-it,Draw,2,stored
```

After the match completes, `Code/scores.csv` records the actual outcome and points:

```csv
match_id,model,prediction,actual_outcome,points,status
740533379,gemma-4-26b-a4b-it,Draw,Draw,1,scored
```

### Run tests

From the repository root:

```bash
PYTHONPATH=Code python3 -m unittest discover -s Code/Testing -p '*_test.py'
```

On Windows PowerShell, set the import path first:

```powershell
$env:PYTHONPATH="Code"
python -m unittest discover -s Code/Testing -p '*_test.py'
```

The unit tests run without API credentials; live fixture refreshes and
predictions require the corresponding credentials described above.

## Roadmap

- [x] Build and deploy the Premier League dashboard MVP
- [ ] Integrate live fixture and result retrieval
- [ ] Integrate AI-generated predictions
- [ ] Score completed matches and build a leaderboard
- [ ] Schedule daily predictions
- [ ] Add Google Sheets synchronization
- [ ] Add multiple prediction models
- [ ] Add fantasy football substitution and transfer policies

## Demo

[Watch the project video walkthrough](https://canva.link/wzd5twdhks5b1hc)
