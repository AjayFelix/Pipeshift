"""Command line entry point: extract -> transform -> load -> reconcile."""
import argparse
import sys
import time

from sqlalchemy.exc import SQLAlchemyError

from pipeshift.extract import run_extract
from pipeshift.load import run_load
from pipeshift.reconcile import run_reconcile
from pipeshift.transform import run_transform

PHASES = {
    "extract": run_extract,
    "transform": run_transform,
    "load": run_load,
    "reconcile": run_reconcile,
}


def run_pipeline(progress=print) -> dict:
    t0 = time.perf_counter()
    results = {}
    for name, phase in PHASES.items():
        progress(f"=== {name} ===")
        results[name] = phase(progress=progress)
    progress(f"pipeline finished in {time.perf_counter() - t0:.1f}s")
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="pipeshift", description="Migrate PostgreSQL to DuckDB or MotherDuck, then reconcile.")
    parser.add_argument("phase", nargs="?", default="run", choices=["run", *PHASES],
                        help="one phase, or 'run' for all of them (default)")
    args = parser.parse_args(argv)
    try:
        if args.phase == "run":
            checks = run_pipeline()["reconcile"]
        else:
            result = PHASES[args.phase]()
            checks = result if args.phase == "reconcile" else []
    except (RuntimeError, FileNotFoundError, SQLAlchemyError) as error:
        print(f"pipeshift: {error}", file=sys.stderr)
        return 2
    # A scheduler or CI job has to see a failed reconciliation as a failed run.
    return 0 if all(c.passed for c in checks) else 1


if __name__ == "__main__":
    sys.exit(main())
