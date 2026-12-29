# Pipeshift

[![CI](https://github.com/AjayFelix/Pipeshift/actions/workflows/ci.yml/badge.svg)](https://github.com/AjayFelix/Pipeshift/actions/workflows/ci.yml)

Pipeshift migrates a PostgreSQL database into a star schema in DuckDB or
MotherDuck, then **proves that the data arrived intact**. After every load it
compares the source and the target with 19 checks, and the run fails if any of
them disagree.

Built by Ajay Felix — portfolio: https://ajayfelix.dev

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/match-dark.png">
  <img alt="The Pipeshift dashboard, headed Source and target match. PostgreSQL values on the left meet equal DuckDB values on the right." src="docs/match-light.png">
</picture>

## Why reconciliation is built in

Matching row counts do not prove a migration is correct. Rows can be joined to
the wrong course, or a blank score can become zero, and every count still
matches. Pipeshift therefore asks both databases the same questions:

| Check | Fault it catches |
| --- | --- |
| Row counts | Rows lost or added |
| Totals of clicks, scores and weights | Values changed on the way |
| Blank counts | Blanks turned into zeros, or the reverse |
| Totals per course | Rows attached to the wrong course |
| Repeated keys and broken links | A star schema that gives wrong answers when joined |

Here is the same migration after 412 rows were deleted and the blank scores were
set to zero on purpose. The submissions count and the score total still match, and
the blank count gives the fault away:

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/differ-dark.png">
  <img alt="The dashboard headed Source and target differ. Interactions, clicks and blank scores are marked in red with the size of each difference." src="docs/differ-light.png">
</picture>

The automated tests do the same: they damage the target one fault at a time and
confirm that the right check fails.

## How it works

```mermaid
flowchart LR
    PG[(PostgreSQL<br>7 tables)] -->|extract| ST[Parquet<br>staging]
    ST -->|transform| SS[Star schema<br>Parquet]
    SS -->|load| TG[(DuckDB or<br>MotherDuck)]
    PG -.->|reconcile| RC{19 checks}
    TG -.->|reconcile| RC
```

| Phase | What it does |
| --- | --- |
| [Extract](src/pipeshift/extract.py) | Reads all tables in one consistent snapshot. The 10.6M-row table is read in batches of 500,000 by primary key, so memory use stays flat. |
| [Transform](src/pipeshift/transform.py) | Builds 3 dimensions and 2 fact tables in DuckDB, with every numeric column cast to a declared type. |
| [Load](src/pipeshift/load.py) | Writes the star schema to a local DuckDB file or to MotherDuck. |
| [Reconcile](src/pipeshift/reconcile.py) | Compares PostgreSQL with the target directly, without using the staging files. |

## Try it

You need Python 3.11 or later and a running PostgreSQL. No cloud account or
download is needed, because the quick start uses a small generated dataset.

```bash
git clone https://github.com/AjayFelix/Pipeshift.git
cd Pipeshift
python3 -m venv .venv && source .venv/bin/activate
pip install -e .

createdb pipeshift
cp .env.example .env                     # edit POSTGRES_DSN if you need a user or password

python scripts/make_sample.py            # generate the sample files
python scripts/load_source.py --sample   # load them into PostgreSQL
pipeshift                                # extract, transform, load, reconcile
```

The run ends like this (shortened):

```
PASS  Rows: interactions                     source      200,000  target      200,000
PASS  Totals: clicks                         source    3,102,336  target    3,102,336
PASS  Blanks: scores                         source          376  target          376
PASS  Per course: clicks                     source    6 courses  target    6 courses
reconciliation: 19 of 19 checks passed
```

`pipeshift` exits with 0 when everything matches, 1 when a check fails and 2 when
a phase cannot run, so a scheduler can act on the result. To run one phase, name
it: `pipeshift extract`. The latest result is also saved to
`data/reconciliation.json` with the time and the databases compared.

### Open the dashboard

```bash
streamlit run app.py
```

| Page | What you can do |
| --- | --- |
| Migration | Run the migration and read the ledger of source and target values. It opens with the last recorded result, including one from the command line. |
| Explore | Look through the star schema and query it with SQL. Only `SELECT` is accepted. |
| Benchmark | Time the same query on both engines. |

### Use the full dataset

```bash
python scripts/download_data.py          # 44 MB
python scripts/load_source.py            # replaces the sample in PostgreSQL
pipeshift
```

### Use MotherDuck as the target

Put a [MotherDuck](https://motherduck.com) token in `.env` as `MOTHERDUCK_TOKEN`
and run `pipeshift` again.

## Benchmark: when does the move pay off?

The same aggregation over the same rows, on local PostgreSQL and on MotherDuck
(median of 3 runs, full dataset, measured on 1 November 2026 with version 1):

| Rows read | PostgreSQL | MotherDuck |
| ---: | ---: | ---: |
| 100,000 | **0.027 s** | 0.218 s |
| 1,000,000 | **0.181 s** | 0.452 s |
| 10,655,280 | 2.068 s | **1.268 s** |

For small reads, PostgreSQL wins, partly because MotherDuck's times include the
trip over the network. On the full table, the column store is faster even with
that cost. To measure it on your own machine, use the Benchmark page or run
`python -m pipeshift.benchmark`.

## Design decisions

- **Types are declared, not inferred.** pandas turns a whole-number column with
  blanks into decimals, so day `19` would arrive as `19.0`. The extract uses
  nullable types, the transform casts each number, and a test covers it.
- **One row per student per course.** Results and registration dates belong to an
  enrolment, so `dim_student` is keyed on student and course, not on student
  alone.
- **DuckDB is the default target.** Anyone can run the project without an account,
  and the same code loads MotherDuck when a token is present.

## Pipeshift and DataBridge

I built two migration projects that answer different questions.

| | Pipeshift | [DataBridge](https://github.com/AjayFelix/DataBridge) |
| --- | --- | --- |
| Question | How do you prove a large migration is correct? | How do you migrate without writing new code for each table? |
| Transformation | Written in Python and SQL | Written in an Excel mapping sheet |
| Loading | Everything, on each run | Only what changed |
| Bad data | Any difference fails the run | Held back, with a reason for each row |
| Data | A public dataset, 10.6 million rows | An invented bank, 75,000 transactions |
| Target | DuckDB or MotherDuck | DuckDB |

## Limits

- Each run is a full reload. There is no incremental load.
- Tables are replaced one after another, so someone querying during a load could
  briefly see new and old tables together.
- Reconciliation reads the live source. If the source changes after the extract,
  the checks will report a difference.
- The automated tests cover the DuckDB target. The MotherDuck target needs an
  account, so it is not part of CI.

## Tests

```bash
pip install -e ".[dev]"
pytest
```

The tests create a temporary `pipeshift_test` database and remove it afterwards.
If your PostgreSQL needs a login, set
`PIPESHIFT_TEST_SERVER=postgresql://user:password@localhost:5432`.

## Data

The full dataset is the [Open University Learning Analytics Dataset](https://archive.ics.uci.edu/dataset/349/open+university+learning+analytics+dataset)
(OULAD) by Kuzilek, Hlosta and Zdrahal, *Scientific Data* 4, 170171 (2017),
licensed under CC BY 4.0. The sample from `make_sample.py` is random and describes
no real student.

The dashboard uses the IBM Plex fonts, included under the
[SIL Open Font License](static/fonts/OFL.txt).
