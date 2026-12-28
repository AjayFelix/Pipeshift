"""Limits the dashboard's SQL panel to reading."""
import duckdb


def require_select(con, sql: str) -> str:
    """Return sql if it is a single SELECT, otherwise raise ValueError."""
    statements = con.extract_statements(sql)
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise ValueError("Only a single SELECT statement can be run here.")
    return sql
