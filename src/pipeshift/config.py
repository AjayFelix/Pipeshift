"""Settings, read from environment variables or a .env file."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import find_dotenv, load_dotenv

# usecwd: look for .env where the command is run, not where the package lives.
load_dotenv(find_dotenv(usecwd=True))

# student_vle has about 10.6M rows, so it is read in batches of this size
# instead of one unbounded query.
BATCH_SIZE = 500_000

TARGETS = ("duckdb", "motherduck")


@dataclass(frozen=True)
class Settings:
    postgres_dsn: str
    target: str
    data_dir: Path
    motherduck_token: str
    motherduck_db: str

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

    @property
    def star_dir(self) -> Path:
        return self.staging_dir / "star"

    @property
    def duckdb_path(self) -> Path:
        return self.data_dir / "pipeshift.duckdb"

    @property
    def reconciliation_path(self) -> Path:
        return self.data_dir / "reconciliation.json"

    @property
    def target_name(self) -> str:
        return f"md:{self.motherduck_db}" if self.target == "motherduck" else self.duckdb_path.name

    @property
    def target_label(self) -> str:
        return "MotherDuck" if self.target == "motherduck" else "DuckDB (local)"

    @property
    def sqlalchemy_url(self) -> str:
        """The DSN with its driver named, because SQLAlchemy's default changed in 2.1."""
        _, _, rest = self.postgres_dsn.partition("://")
        return f"postgresql+psycopg2://{rest}"


def get_settings() -> Settings:
    token = os.environ.get("MOTHERDUCK_TOKEN", "").strip()
    # Without an explicit choice, use MotherDuck only when a token is available,
    # so a fresh clone works with no cloud account.
    target = os.environ.get("PIPESHIFT_TARGET", "").strip().lower()
    target = target or ("motherduck" if token else "duckdb")
    if target not in TARGETS:
        raise RuntimeError(f"PIPESHIFT_TARGET must be one of {TARGETS}, not {target!r}")
    if target == "motherduck" and not token:
        raise RuntimeError("PIPESHIFT_TARGET is motherduck but MOTHERDUCK_TOKEN is not set (check .env)")
    return Settings(
        postgres_dsn=os.environ.get("POSTGRES_DSN") or "postgresql://localhost:5432/pipeshift",
        target=target,
        data_dir=Path(os.environ.get("PIPESHIFT_DATA_DIR") or "data"),
        motherduck_token=token,
        motherduck_db=os.environ.get("MOTHERDUCK_DB") or "pipeshift",
    )
