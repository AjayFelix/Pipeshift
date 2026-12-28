"""Pipeshift dashboard: run the migration, check it, explore it, benchmark it."""
import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st
from sqlalchemy.exc import SQLAlchemyError

from pipeshift.benchmark import run_benchmark
from pipeshift.config import get_settings
from pipeshift.load import connect_target
from pipeshift.pipeline import PHASES, run_pipeline
from pipeshift.reconcile import run_reconcile
from pipeshift.sql_guard import require_select
from pipeshift.transform import STAR_TABLES

ERRORS = (RuntimeError, FileNotFoundError, SQLAlchemyError, duckdb.Error, ValueError)

st.set_page_config(page_title="Pipeshift", layout="wide")

try:
    settings = get_settings()
except RuntimeError as error:
    st.error(str(error))
    st.stop()


def run_with_log(label, fn):
    lines = []
    with st.status(label, expanded=True) as status:
        log = st.empty()

        def progress(message):
            lines.append(message)
            log.code("\n".join(lines), language=None)

        try:
            result = fn(progress=progress)
        except ERRORS as error:
            status.update(label=f"{label} failed", state="error")
            st.error(str(error))
            return None
        status.update(label=f"{label} finished", state="complete", expanded=False)
    return result


def show_checks(result):
    checks, failed = result.checks, result.failed
    if failed:
        st.error(f"{len(failed)} of {len(checks)} checks failed. The target does not match the source.")
    else:
        st.success(f"All {len(checks)} checks passed. The target matches the source.")
    table = pd.DataFrame([{"Result": "Pass" if c.passed else "Fail", "Check": c.label,
                           "Source": c.source, "Target": c.target} for c in checks])
    st.dataframe(table, hide_index=True, width="stretch", height=36 * (len(checks) + 1))


st.sidebar.title("Pipeshift")
st.sidebar.caption(f"PostgreSQL to {settings.target_label}")
page = st.sidebar.radio("Page", ["Migrate", "Reconcile", "Explore", "Benchmark"],
                        label_visibility="collapsed")

if page == "Migrate":
    st.header("Migrate")
    st.write(f"Copies the source tables from PostgreSQL, reshapes them into a star schema, "
             f"loads them into {settings.target_label} and checks the result against the source.")
    run_all = st.button("Run the full migration", type="primary")
    with st.expander("Run one phase"):
        columns = st.columns(len(PHASES))
        clicked = [name for column, name in zip(columns, PHASES, strict=True)
                   if column.button(name.capitalize(), width="stretch")]
    if run_all:
        results = run_with_log("Migration", run_pipeline)
        if results:
            show_checks(results["reconcile"])
    elif clicked:
        result = run_with_log(clicked[0].capitalize(), PHASES[clicked[0]])
        if result and clicked[0] == "reconcile":
            show_checks(result)

elif page == "Reconcile":
    st.header("Reconcile")
    st.write("Asks PostgreSQL and the target the same questions and compares the answers: "
             "row counts, totals, blanks, per-course totals and key integrity.")
    if st.button("Run the checks", type="primary"):
        st.session_state["checks"] = run_with_log("Reconciliation", run_reconcile)
    if st.session_state.get("checks"):
        show_checks(st.session_state["checks"])

elif page == "Explore":
    st.header("Explore")
    try:
        with connect_target() as con:
            loaded = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
            if not set(STAR_TABLES) <= loaded:
                st.info("The target is empty. Run the migration first.")
                st.stop()
            counts = [(t, con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]) for t in STAR_TABLES]
            st.dataframe(pd.DataFrame(counts, columns=["Table", "Rows"]), hide_index=True)
            table = st.selectbox("Preview a table", list(STAR_TABLES))
            preview = con.execute(f"SELECT * FROM {table} LIMIT 100").df()
            st.dataframe(preview, hide_index=True, width="stretch")

            st.subheader("Query the star schema")
            sql = st.text_area("SQL (read only)", height=150, value=(
                "SELECT code_module, activity_type, sum(sum_click) AS clicks\n"
                "FROM fact_vle_interaction JOIN dim_course USING (course_key)\n"
                "GROUP BY ALL ORDER BY clicks DESC LIMIT 20"))
            if st.button("Run query"):
                st.dataframe(con.execute(require_select(con, sql)).df(), hide_index=True, width="stretch")
    except ERRORS as error:
        st.error(str(error))

else:
    st.header("Benchmark")
    st.write("Runs the same aggregation over the same rows on both engines. PostgreSQL keeps its "
             "normal OLTP indexes. Times include the network trip when the target is MotherDuck.")
    repeats = st.slider("Runs per measurement (the median is shown)", 1, 5, 3)
    if st.button("Run the benchmark", type="primary"):
        st.session_state["benchmark"] = run_with_log(
            "Benchmark", lambda progress: run_benchmark(repeats=repeats, progress=progress))
    results = st.session_state.get("benchmark")
    if results is not None:
        summary = results.groupby(["engine", "rows"], as_index=False)["seconds"].median()
        summary["rows"] = summary["rows"].map("{:,}".format)
        chart = px.bar(summary, x="rows", y="seconds", color="engine", barmode="group", text_auto=".3f",
                       category_orders={"engine": ["PostgreSQL", settings.target_label]},
                       color_discrete_sequence=["#336791", "#E08A00"],
                       labels={"rows": "Rows read", "seconds": "Median time (seconds)", "engine": ""})
        chart.update_xaxes(type="category")
        st.plotly_chart(chart, width="stretch")
        st.dataframe(summary.pivot(index="rows", columns="engine", values="seconds"), width="stretch")
