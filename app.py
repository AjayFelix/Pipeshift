"""Pipeshift dashboard: run the migration, read the ledger, explore and benchmark."""
from pathlib import Path

import duckdb
import plotly.graph_objects as go
import streamlit as st
from sqlalchemy.exc import OperationalError, ProgrammingError, SQLAlchemyError

from pipeshift.benchmark import run_benchmark, summarise
from pipeshift.config import get_settings
from pipeshift.ledger import headline, ledger_html
from pipeshift.load import connect_target
from pipeshift.pipeline import run_pipeline
from pipeshift.reconcile import Reconciliation, run_reconcile
from pipeshift.sql_guard import require_select
from pipeshift.transform import STAR_TABLES

STATIC = Path(__file__).parent / "static"
ERRORS = (RuntimeError, FileNotFoundError, SQLAlchemyError, duckdb.Error, ValueError)

# Amber is always the source and teal is always the target.
COLORS = {
    "light": {"ink": "#0c1320", "muted": "#4a5566", "line": "#dde3ea", "spine": "#e9edf2",
              "source": "#c9730a", "target": "#0a8a79",
              "alert": "#b3261e", "alert-tint": "#fbe9e7", "on-alert": "#ffffff"},
    "dark": {"ink": "#f3f6fa", "muted": "#a3aebd", "line": "#232d3b", "spine": "#151c27",
             "source": "#d08a2e", "target": "#2ba893",
             "alert": "#ff8a80", "alert-tint": "#331a1c", "on-alert": "#0b1018"},
}


def explain(error: Exception, settings) -> str:
    """Say what went wrong and what to do about it."""
    if isinstance(error, OperationalError):
        return ("PostgreSQL did not accept the connection. Check that it is running and that "
                f"POSTGRES_DSN in .env is right.\n\n`{str(error.orig).strip().splitlines()[0]}`")
    if isinstance(error, ProgrammingError):
        return ("The source database has no tables yet. Fill it with the sample data:\n\n"
                "`python scripts/make_sample.py`\n\n`python scripts/load_source.py --sample`")
    if isinstance(error, duckdb.CatalogException):
        return f"{settings.target_label} does not hold the migrated tables yet. Run the migration first."
    return str(error)


def run(label: str, fn, settings):
    """Run fn while showing its log. Returns None if it failed."""
    lines = []
    with st.status(label, expanded=True) as status:
        log = st.empty()

        def progress(message):
            lines.append(message)
            log.code("\n".join(lines[-14:]), language=None)

        try:
            return fn(progress=progress)
        except ERRORS as error:
            status.update(label="Stopped before finishing", state="error", expanded=bool(lines))
            problem = explain(error, settings)
    # Outside the status box, because a closed box would hide the explanation.
    st.error(problem)
    return None


def migration_page():
    settings = get_settings()
    result = Reconciliation.load(settings.reconciliation_path)
    heading = st.empty()

    def say(title, detail):
        with heading.container():
            st.title(title, anchor=False)
            st.html(f'<p class="verdict-line">{detail}</p>')

    say(*headline(result))
    with st.container(horizontal=True):
        migrate = st.button("Run migration", type="primary")
        check = result is not None and st.button("Check again")

    # During a run, the last verdict and ledger are replaced, because they may no longer be true.
    ledger = st.empty()
    if migrate or check:
        task = "migration" if migrate else "check"
        say(f"Running the {task}", "The result appears here when every check has finished.")
        if run(f"Running the {task}", run_pipeline if migrate else run_reconcile, settings):
            st.rerun()
        say(f"The {task} did not finish", "Fix the problem below, then run it again.")
    elif result:
        ledger.html(ledger_html(result, settings.target_label))


def explore_page():
    settings = get_settings()
    st.title("Explore the star schema", anchor=False)
    try:
        with connect_target() as con:
            counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in STAR_TABLES}
            tables, preview = st.columns([2, 5], gap="medium")
            with tables:
                table = st.radio("Table", list(STAR_TABLES),
                                 captions=[f"{n:,} rows" for n in counts.values()])
            with preview:
                st.caption(f"First 100 rows of {table}")
                rows = con.execute(f"SELECT * FROM {table} LIMIT 100").df()
                st.dataframe(rows, hide_index=True, height=min(390, 37 + 35 * len(rows)))

            st.header("Ask a question in SQL", anchor=False)
            sql = st.text_area("Query, read only", height=130, value=(
                "SELECT code_module, activity_type, sum(sum_click) AS clicks\n"
                "FROM fact_vle_interaction JOIN dim_course USING (course_key)\n"
                "GROUP BY ALL ORDER BY clicks DESC LIMIT 20"))
            if st.button("Run query", type="primary"):
                st.dataframe(con.execute(require_select(con, sql)).df(), hide_index=True)
    except ERRORS as error:
        st.info(explain(error, settings))


def benchmark_chart(summary, target_label: str, colors: dict) -> go.Figure:
    figure = go.Figure()
    labels = [f"{rows:,} rows" for rows in summary.index]
    for engine, color in (("PostgreSQL", colors["source"]), (target_label, colors["target"])):
        figure.add_bar(name=engine, y=labels, x=summary[engine], orientation="h", width=0.26,
                       marker={"color": color, "cornerradius": 4},
                       text=[f"{s:.3f} s" for s in summary[engine]], textposition="outside", cliponaxis=False,
                       hovertemplate=f"{engine}, %{{y}}<br>%{{x:.3f}} seconds<extra></extra>")
    font = {"family": "IBM Plex Sans, sans-serif", "size": 15, "color": colors["ink"]}
    figure.update_layout(
        barmode="group", height=50 + 88 * len(labels), font=font,
        margin={"l": 0, "r": 80, "t": 40, "b": 0},
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0, "traceorder": "normal"},
        xaxis={"visible": False, "rangemode": "tozero"},
        yaxis={"autorange": "reversed", "automargin": True, "ticksuffix": "  "})
    return figure


def benchmark_page():
    settings = get_settings()
    results = st.session_state.get("benchmark")
    summary, finding = summarise(results) if results is not None else (None, "Which engine answers faster?")
    st.title(finding, anchor=False)
    st.write("Both engines run the same aggregation over the same rows, and each bar is the median time. "
             "PostgreSQL keeps the indexes a live system would have. "
             "With MotherDuck, times include the trip over the network.")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        clicked = st.button("Run benchmark", type="primary")
        repeats = st.number_input("Runs for each measurement", 1, 9, 3, width=220)
    if clicked:
        results = run("Running the benchmark", lambda progress: run_benchmark(repeats, progress), settings)
        if results is not None:
            st.session_state["benchmark"] = results
            st.rerun()
    elif summary is not None:
        st.plotly_chart(benchmark_chart(summary, settings.target_label, COLORS[theme]),
                        theme=None, config={"displayModeBar": False})
        with st.expander("Show the numbers"):
            st.dataframe(summary.rename_axis("Rows").rename(columns=lambda c: f"{c} (seconds)"))


st.set_page_config(page_title="Pipeshift", page_icon=str(STATIC / "icon.svg"), layout="wide")
theme = "dark" if st.context.theme.type == "dark" else "light"
st.logo(str(STATIC / f"wordmark-{theme}.svg"), size="large")
variables = "".join(f"--{name}:{value};" for name, value in COLORS[theme].items())
st.html(f"<style>.stApp{{{variables}}}\n{(STATIC / 'ledger.css').read_text()}</style>")

page = st.navigation([
    st.Page(migration_page, title="Migration", default=True),
    st.Page(explore_page, title="Explore", url_path="explore"),
    st.Page(benchmark_page, title="Benchmark", url_path="benchmark"),
], position="top")
try:
    get_settings()
except RuntimeError as error:
    st.error(str(error))
    st.stop()
page.run()
