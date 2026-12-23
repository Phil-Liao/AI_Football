"""UI-only prototype for the AI Football Premier League dashboard."""

import html
from pathlib import Path

import altair as alt
import dotenv
import pandas as pd
import requests
import streamlit as st

from main import MainApplication


dotenv.load_dotenv(Path(__file__).with_name(".env"))

st.set_page_config(
    page_title="AI Football | Premier League",
    page_icon="⚽",
    layout="wide",
)


@st.cache_resource
def _application() -> MainApplication:
    return MainApplication(Path(__file__).parent)


application = _application()
application.start_daily_predictions()

stylesheet = Path(__file__).with_name("style.css").read_text(encoding="utf-8")
st.markdown(f"<style>{stylesheet}</style>", unsafe_allow_html=True)

def _set_active_page(page: str) -> None:
    st.session_state.active_page = page


page = st.session_state.get("active_page", "Matchday")
navigation = st.columns([1.5, 1, 1.1, 1.1, 1.3])
with navigation[0]:
    st.markdown('<div class="nav-brand">TOUCHLINE <span>AI</span></div>', unsafe_allow_html=True)
with navigation[1]:
    st.button(
        "Matchday",
        type="primary" if page == "Matchday" else "secondary",
        width="stretch",
        key="nav_matchday",
        on_click=_set_active_page,
        args=("Matchday",),
    )
with navigation[2]:
    st.button(
        "Leaderboard",
        type="primary" if page == "Leaderboard" else "secondary",
        width="stretch",
        key="nav_leaderboard",
        on_click=_set_active_page,
        args=("Leaderboard",),
    )
with navigation[3]:
    st.button(
        "Documentation",
        type="primary" if page == "Documentation" else "secondary",
        width="stretch",
        key="nav_documentation",
        on_click=_set_active_page,
        args=("Documentation",),
    )
with navigation[4]:
    st.markdown(
        '<div class="nav-league"><div class="league-pill">PREMIER LEAGUE</div></div>',
        unsafe_allow_html=True,
    )
st.markdown('<div class="eyebrow">THE BEAUTIFUL GAME, WITH A SECOND OPINION</div>', unsafe_allow_html=True)
st.markdown('<div class="hero-title">Every match has<br>another point of view.</div>', unsafe_allow_html=True)
st.markdown('<div class="hero-copy">Prediction models call the fixtures. The table keeps score.</div>', unsafe_allow_html=True)

if page == "Documentation":
    st.markdown('<div class="section-head"><p class="section-title">How Touchline AI works</p></div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="documentation-page">'
        '<section class="documentation-section">'
        '<div class="documentation-step">01</div>'
        '<h3>Fixtures are collected</h3>'
        '<p>Premier League fixtures come from FootballData.io and are stored in the <strong>data</strong> worksheet. Refresh fixtures retrieves matches and updates scores for completed fixtures.</p>'
        '</section>'
        '<section class="documentation-section">'
        '<div class="documentation-step">02</div>'
        '<h3>Models make predictions</h3>'
        '<p>Registered AI providers receive the fixture and relevant match context, then return a short outcome: a home win, draw, or away win. Responses are saved in the <strong>predictions</strong> worksheet.</p>'
        '</section>'
        '<section class="documentation-section">'
        '<div class="documentation-step">03</div>'
        '<h3>Completed matches are scored</h3>'
        '<p>After a fixture finishes, the app compares each prediction with the actual result. Correct predictions earn points and the resulting history is saved in the <strong>scores</strong> worksheet.</p>'
        '</section>'
        '<section class="documentation-section">'
        '<div class="documentation-step">04</div>'
        '<h3>Performance is ranked</h3>'
        '<p>The Leaderboard totals predictions, correct calls, and points for every active model. Matchday displays upcoming and completed fixtures together with the latest model predictions.</p>'
        '</section>'
        '</div>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="documentation-note"><strong>Data storage:</strong> The app uses Google Sheets as its runtime data store. The dashboard reads fixture, prediction, and score records, while API credentials enable refreshes and model calls.</div>',
        unsafe_allow_html=True,
    )
    st.markdown('<div class="dashboard-footer">Sample dashboard · Premier League · Prediction models</div>', unsafe_allow_html=True)
    st.stop()

toolbar = st.columns([1, 1, 2, 2])
with toolbar[0]:
    season_picker = st.empty()
with toolbar[1]:
    fixture_filter = st.selectbox("Fixtures", ["All matches", "Upcoming", "Completed"])
with toolbar[3]:
    st.write("")
    refresh_clicked = st.button(
        "↻  Refresh fixtures", type="primary", width="stretch"
    )

if refresh_clicked:
    try:
        with st.spinner("Refreshing Premier League fixtures..."):
            _refreshed_matches, refreshed_count = application.refresh_fixtures()
    except (requests.exceptions.RequestException, ValueError) as error:
        st.error(f"Could not refresh fixtures: {error}")
    else:
        st.success(f"Refreshed {refreshed_count} Premier League fixtures.")

dashboard = application.load_dashboard()
all_fixtures = dashboard["fixtures"]
kickoff_dates = pd.to_datetime(all_fixtures["match_date"], errors="coerce")
season_start_years = kickoff_dates.dt.year - (kickoff_dates.dt.month < 8).astype(int)
season_options = sorted(
    {
        f"{int(year)}/{(int(year) + 1) % 100:02d}"
        for year in season_start_years.dropna()
    },
    reverse=True,
)

with season_picker:
    if season_options:
        selected_season = st.selectbox("Season", season_options)
    else:
        st.selectbox("Season", ["No season data"], disabled=True)
        selected_season = None

if selected_season is not None:
    selected_start_year = int(selected_season.split("/", maxsplit=1)[0])
    all_fixtures = all_fixtures.loc[season_start_years == selected_start_year]

if page == "Policy":
    st.markdown('<div class="section-head"><p class="section-title">Website policy</p></div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="policy-page">'
        '<section class="policy-section">'
        '<h3>Purpose and responsible use</h3>'
        '<p>Touchline AI provides football fixture information and automated match predictions for informational and entertainment purposes only. Predictions are not guarantees and should not be used as the basis for gambling or financial decisions.</p>'
        '</section>'
        '<section class="policy-section">'
        '<h3>Data and external sources</h3>'
        '<p>Fixture, status, and score data may come from external football data services. Information can be delayed or change after publication. The application refreshes stored fixture data when a refresh is requested or scheduled.</p>'
        '</section>'
        '<section class="policy-section">'
        '<h3>Prediction models</h3>'
        '<p>Each model generates a prediction from the information available to it. Model availability, prompt changes, provider outages, and incomplete context can affect output quality. Predictions marked as unavailable are not recommendations.</p>'
        '</section>'
        '<section class="policy-section">'
        '<h3>Privacy</h3>'
        '<p>The dashboard stores football fixtures, model predictions, and scoring history needed to operate the service. It does not ask users to provide personal account information. Service credentials and API keys should remain private environment configuration.</p>'
        '</section>'
        '<section class="policy-section">'
        '<h3>Fair use and accountability</h3>'
        '<p>Do not misuse providers, attempt to bypass access controls, or use the application in a way that harms its availability. Results are historical and intended to support transparent comparison across registered models.</p>'
        '</section>'
        '</div>',
        unsafe_allow_html=True,
    )
    st.markdown('<div class="dashboard-footer">Sample dashboard · Premier League · Prediction models</div>', unsafe_allow_html=True)
    st.button("Back to Matchday", key="policy_back_matchday", on_click=_set_active_page, args=("Matchday",), width="stretch")
    st.stop()

stored_predictions = dashboard["predictions"]
active_model_names = dashboard["active_model_names"]
model_summaries = dashboard.get("model_summaries", [])

prediction_count = sum(
    int(model["prediction_count"])
    for model in model_summaries
)
total_points = sum(
    int(model["points"])
    for model in model_summaries
)

metrics = st.columns(3)
for column, label, value in zip(
    metrics,
    ["Season fixtures", "Model predictions", "Bot points"],
    [str(len(all_fixtures)), str(prediction_count), str(total_points)],
):
    with column:
        st.markdown(
            f'<div class="metric"><div class="metric-label">{label}</div>'
            f'<div class="metric-value">{value}</div></div>',
            unsafe_allow_html=True,
        )

st.markdown('<div class="section-head"><p class="section-title">Prediction models</p></div>', unsafe_allow_html=True)
if model_summaries:
    model_rows = [
        {
            "Model": model["name"],
            "Provider": model["model_id"],
            "Predictions": int(model["prediction_count"]),
            "Points": int(model["points"]),
        }
        for model in model_summaries
    ]
    st.dataframe(model_rows, width="stretch", hide_index=True)
else:
    st.info("No prediction providers registered.")

if page == "Leaderboard":
    st.markdown('<div class="section-head"><p class="section-title">Bot leaderboard</p></div>', unsafe_allow_html=True)
    st.markdown("#### Points over time")
    scores = dashboard["scores"]
    if scores.empty:
        st.info("Points history will appear here after completed matches are scored.")
    else:
        chart_scores = scores.copy()
        active_model_ids = set(
            dashboard.get("active_model_ids", active_model_names.keys())
        )
        chart_scores = chart_scores.loc[
            chart_scores["model"].fillna("").astype(str).isin(active_model_ids)
        ].copy()
        chart_scores["match_date"] = (
            pd.to_datetime(chart_scores["match_date"], errors="coerce", utc=True)
            .dt.tz_localize(None)
            .dt.normalize()
        )
        chart_scores["points"] = pd.to_numeric(
            chart_scores["points"], errors="coerce"
        ).fillna(0)
        chart_scores = chart_scores.dropna(subset=["match_date"])
        if selected_season is not None:
            season_start = pd.Timestamp(
                year=selected_start_year, month=8, day=1
            )
            season_end = pd.Timestamp(
                year=selected_start_year + 1, month=8, day=1
            )
            chart_scores = chart_scores.loc[
                (chart_scores["match_date"] >= season_start)
                & (chart_scores["match_date"] < season_end)
            ]

        if chart_scores.empty:
            st.info("No scored matches found for this season.")
        else:
            chart_scores["model"] = chart_scores["model"].map(
                lambda model_id: active_model_names.get(
                    str(model_id), str(model_id)
                )
            )
            daily_points = chart_scores.groupby(
                ["match_date", "model"], as_index=False
            )["points"].sum()
            points_over_time = (
                daily_points.pivot(
                    index="match_date", columns="model", values="points"
                )
                .fillna(0)
                .sort_index()
                .cumsum()
            )
            chart_data = points_over_time.rename_axis("match_date").reset_index().melt(
                id_vars="match_date",
                var_name="model",
                value_name="points",
            )
            points_chart = (
                alt.Chart(chart_data)
                .mark_line(point=True)
                .encode(
                    x=alt.X("match_date:T", title="Match date"),
                    y=alt.Y(
                        "points:Q",
                        title="Cumulative points",
                        scale=alt.Scale(domainMin=0),
                    ),
                    color=alt.Color(
                        "model:N",
                        title="Model",
                        scale=alt.Scale(
                            range=["#176b4c", "#247b53", "#8fbe9a", "#102b23"]
                        ),
                    ),
                    tooltip=[
                        alt.Tooltip("match_date:T", title="Match date"),
                        alt.Tooltip("model:N", title="Model"),
                        alt.Tooltip("points:Q", title="Cumulative points"),
                    ],
                )
                .properties(
                    title="Cumulative Model Points by Match Date",
                    height=350,
                    background="#ffffff",
                )
                .configure_axis(
                    domainColor="#dce5dc",
                    gridColor="#e5ebe5",
                    labelColor="#718078",
                    labelFont="DM Sans",
                    tickColor="#dce5dc",
                    titleColor="#668071",
                    titleFont="DM Sans",
                )
                .configure_legend(
                    labelColor="#40564a",
                    labelFont="DM Sans",
                    titleColor="#102b23",
                    titleFont="DM Sans",
                )
                .configure_title(
                    anchor="start",
                    color="#102b23",
                    font="DM Sans",
                    fontSize=16,
                )
                .configure_view(stroke="#e5ebe5")
            )
            st.altair_chart(points_chart, width="stretch")

    leaderboard = dashboard["leaderboard"]
    if leaderboard.empty:
        st.info("Leaderboard scores will appear here after completed matches are scored.")
    else:
        display_rows = []
        active_model_ids = set(
            dashboard.get("active_model_ids", active_model_names.keys())
        )
        for row in leaderboard.to_dict("records"):
            if str(row["model"]) not in active_model_ids:
                continue
            model_name = active_model_names.get(str(row["model"]), str(row["model"]))
            display_rows.append(
                {
                    "Model": model_name,
                    "Predictions": int(row["predictions"]),
                    "Correct": int(row["correct"]),
                    "Points": int(row["points"]),
                    "Accuracy": f'{float(row["accuracy"]):.1%}',
                }
            )
        columns = ["Model", "Predictions", "Correct", "Points", "Accuracy"]
        header_cells = "".join(
            f'<th scope="col" class="{"numeric-cell" if column != "Model" else ""}">'
            f"{html.escape(column)}</th>"
            for column in columns
        )
        table_rows = []
        for row in display_rows:
            model_cell = (
                f'<th scope="row">{html.escape(str(row["Model"]))}</th>'
            )
            value_cells = []
            for column in columns[1:]:
                classes = "numeric-cell"
                if column == "Points":
                    classes += " points-cell"
                value_cells.append(
                    f'<td class="{classes}">'
                    f"{html.escape(str(row[column]))}</td>"
                )
            table_rows.append(
                f"<tr>{model_cell}{''.join(value_cells)}</tr>"
            )
        st.markdown(
            '<div class="leaderboard-table-wrap">'
            '<table class="leaderboard-table">'
            f"<thead><tr>{header_cells}</tr></thead>"
            f"<tbody>{''.join(table_rows)}</tbody>"
            "</table></div>",
            unsafe_allow_html=True,
        )
else:
    fixtures = all_fixtures
    completed_statuses = {"complete", "completed", "finished", "ft"}
    statuses = fixtures["status"].fillna("").astype(str).str.strip().str.lower()
    if fixture_filter == "Upcoming":
        kickoff_times = pd.to_datetime(fixtures["match_date"], errors="coerce", utc=True)
        future_kickoffs = kickoff_times > pd.Timestamp.now(tz="UTC")
        fixtures = fixtures.loc[future_kickoffs & ~statuses.isin(completed_statuses)]
    elif fixture_filter == "Completed":
        fixtures = fixtures.loc[statuses.isin(completed_statuses)]

    stored_predictions = dashboard["predictions"]
    active_model_names = dashboard["active_model_names"]
    active_model_ids = set(dashboard.get("active_model_ids", active_model_names))
    active_model_display_names = set(active_model_names.values())
    disk_predictions: dict[str, dict[str, str]] = {}
    for row in stored_predictions.to_dict("records"):
        match_id = str(row.get("match_id", ""))
        model_id = str(row.get("model", ""))
        prediction = str(row.get("prediction", "")).strip()
        if match_id and model_id in active_model_ids:
            if prediction and not prediction.lower().startswith("prediction unavailable"):
                model_name = active_model_names[model_id]
                disk_predictions.setdefault(model_name, {})[match_id] = prediction

    heading, action = st.columns([3, 1])
    with heading:
        st.markdown('<div class="section-head"><p class="section-title">Matchday fixtures</p></div>', unsafe_allow_html=True)
    with action:
        st.write("")
        predict_clicked = st.button(
            "✦  Update predictions", width="stretch", key="predict_upcoming"
        )

    if predict_clicked:
        if all_fixtures.empty:
            st.warning("No stored fixtures found. Run football_data.py to fetch the matchday fixtures.")
        else:
            with st.spinner("The models are predicting missing matches..."):
                new_predictions = application.predict_missing(
                    all_fixtures,
                    refresh_existing=True,
                )
                merged_predictions = {
                    model_name: dict(model_predictions)
                    for model_name, model_predictions in disk_predictions.items()
                }
                for model_name, model_predictions in new_predictions.items():
                    merged_predictions.setdefault(model_name, {}).update(
                        model_predictions
                    )
                st.session_state.model_predictions = merged_predictions

    if all_fixtures.empty:
        st.info("No stored fixtures found. Run football_data.py to fetch the matchday fixtures.")
    elif fixtures.empty:
        st.info(f"No {fixture_filter.lower()} fixtures found.")

    session_predictions = st.session_state.get("model_predictions", {})
    predictions = {
        model_name: dict(model_predictions)
        for model_name, model_predictions in disk_predictions.items()
    }
    if isinstance(session_predictions, dict):
        for model_name, model_predictions in session_predictions.items():
            if model_name in active_model_display_names and isinstance(model_predictions, dict):
                for match_id, value in model_predictions.items():
                    if not isinstance(value, str):
                        continue
                    value = value.strip()
                    if value and not value.lower().startswith("prediction unavailable"):
                        predictions.setdefault(model_name, {})[match_id] = value
    st.session_state.model_predictions = predictions

    for fixture in fixtures.to_dict("records"):
        kickoff = fixture.get("match_date", "")
        home = fixture.get("home_team", "")
        away = fixture.get("away_team", "")
        home_score = fixture.get("home_score", "")
        away_score = fixture.get("away_score", "")
        fixture_status = str(fixture.get("status", "")).strip().lower()
        score = (
            f"{home_score} – {away_score}"
            if fixture_status in completed_statuses
            and str(home_score) not in ("", "nan")
            and str(away_score) not in ("", "nan")
            else "vs"
        )
        status = str(fixture.get("status", "")).upper() or "UPCOMING"
        match_id = str(fixture.get("match_id", ""))
        match_predictions = [
            '<div class="prediction-item">'
            f'<span class="prediction-model">{html.escape(model_name)}:</span> '
            f'{html.escape(model_predictions[match_id])}</div>'
            for model_name, model_predictions in predictions.items()
            if match_id in model_predictions
        ]
        prediction = "".join(match_predictions) or (
            '<div class="prediction-item">Prediction pending</div>'
        )
        st.markdown(
            '<div class="match-card">'
            f'<div class="match-date">{kickoff}</div>'
            f'<div class="teams">{home} <span class="team-separator">vs</span> {away}</div>'
            f'<div class="score">{score}</div>'
            f'<div class="prediction">{prediction}</div>'
            f'<div class="status">{status}</div>'
            '</div>',
            unsafe_allow_html=True,
        )

footer_left, footer_right = st.columns([4, 1])
with footer_left:
    st.markdown(
        '<div class="dashboard-footer">'
        'Sample dashboard · Premier League · Prediction models</div>',
        unsafe_allow_html=True,
    )
with footer_right:
    st.button(
        "Policy",
        key="footer_policy",
        on_click=_set_active_page,
        args=("Policy",),
        width="stretch",
    )
