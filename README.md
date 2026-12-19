# AI_Football

A Premier League match dashboard focused on fixtures, predictions, scores, and model performance.

**Live demo:** [touchline.streamlit.app](https://touchline.streamlit.app/)

## MVP

The dashboard presents Premier League fixtures, predictions, scores, and model
performance. Google Sheets is the only runtime data store; configure its
service account before starting the dashboard. Fixture refresh and AI-generated
predictions also require their respective API credentials.

## The Problem

Football fans and fantasy players often rely on intuition or fragmented information to predict match outcomes. AI_Football aims to give an English Premier League match an automated second opinion, preserve each model's prediction, and score it against the actual result so that model performance can be compared over time.

## How It Works

The Streamlit dashboard reads fixtures, predictions, and scores from the
`touchline` Google spreadsheet, using the `data`, `predictions`, and `scores`
worksheet tabs. It visualizes those records and can optionally refresh
fixtures and generate predictions through external APIs.

### MVP diagram

The MVP dashboard flow is shown below.

![AI_Football MVP diagram](System_Diagram.drawio.svg)

### Original system diagram (not AI generated)

The original, hand-created system diagram is preserved below for historical
reference.

![AI_Football original system diagram](System_Diagram.original.drawio.svg)

The data flow is:

1. `Code/app.py` starts the Streamlit dashboard.
2. The storage layer reads and writes the `data`, `predictions`, and `scores`
   tabs in the `touchline` Google spreadsheet.
3. pandas and Altair turn the sheet records into tables and charts.

## Tech Stack

- **Language:** Python 3
- **Dashboard:** Streamlit
- **Data and charting:** pandas, Altair
- **Data source:** Google Sheets
- **Integrations:** APScheduler, requests, python-dotenv, Google Gen AI SDK,
  [FootballData.io](https://footballdata.io/), and OpenRouter

## Setup and Run

### 1. Prerequisites

Install Python 3.10 or newer and `git`. A Google service account is required
for the dashboard to access its spreadsheet.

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

### 5. Configure credentials

Create `Code/.env` from the included template:

macOS/Linux:

```bash
cp Code/.env.example Code/.env
```

Windows PowerShell:

```powershell
Copy-Item Code/.env.example Code/.env
```

Configure the Google service account for dashboard storage. Add the other
credentials to enable fixture refresh and prediction providers:

```dotenv
GOOGLE_API_KEY=your_google_ai_api_key
GOOGLE_API_KEY2=your_second_google_ai_api_key
OPEN_ROUTER_KEY=your_openrouter_api_key
OPEN_ROUTER_KEY2=your_second_openrouter_api_key
FOOTBALLDATAIO_KEY=your_footballdata_io_api_key
GOOGLE_SERVICE_ACCOUNT_JSON=/path/to/service-account.json
```

`GOOGLE_SERVICE_ACCOUNT_JSON` can be the path to the service-account JSON
file, or the complete JSON object itself. Share the existing `touchline`
spreadsheet with the service account's `client_email` as an editor, and enable
both the Google Sheets API and Google Drive API in its Google Cloud project.
The app creates the `data`, `predictions`, and `scores` worksheet tabs if they
do not exist. Missing credentials or Sheets access errors stop storage
operations; there is no local fallback.

Keep `Code/.env` and the service account key private; `.env` is ignored by Git.
Writes are coalesced by worksheet and flushed to Sheets before subsequent reads
and on graceful shutdown. Worksheet reads are cached for 10 seconds, so edits
made directly in Sheets can take up to 10 seconds to appear in the app. The
existing CSV files in `Code/` are not read or updated; import any records you
need from them into the corresponding worksheet before running the app.

### 6. Start the dashboard

```bash
streamlit run Code/app.py
```

Open the local URL printed by Streamlit, usually `http://localhost:8501`. The
app loads data from Google Sheets. Use **Refresh fixtures** to retrieve
yesterday's and tomorrow's Premier League matches, or use **Predict missing**
to generate and store predictions that do not already exist. These controls
require their corresponding API credentials.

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

The response is stored as a row in the `predictions` worksheet.

After the match completes, the `scores` worksheet records the actual outcome
and points.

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

The unit tests use an in-memory Google Sheets fake and run without live
credentials. The app itself requires the Google Sheets service account.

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
