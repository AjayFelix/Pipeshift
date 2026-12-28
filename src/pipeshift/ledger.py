"""Draws a reconciliation as a ledger: source on the left, target on the right."""
from html import escape
from itertools import groupby

from pipeshift.reconcile import Check, Reconciliation

GROUP_TITLES = {
    "Rows": "Row counts",
    "Totals": "Totals",
    "Blanks": "Blank values",
    "Per course": "Totals for each course",
    "Keys": "Keys in the star schema",
}


def headline(result: Reconciliation | None) -> tuple[str, str]:
    """The verdict in one line, and a sentence that explains it."""
    if result is None:
        return ("Nothing has been migrated yet",
                "Run the migration to copy the source into a star schema and check every total against it.")
    when = f"{result.checked_at.day} {result.checked_at:%B %Y at %H:%M}"
    total, failed = len(result.checks), len(result.failed)
    if not failed:
        return "Source and target match", f"All {total} checks passed on {when}."
    return "Source and target differ", f"{failed} of {total} checks failed on {when}."


def _row(check: Check) -> str:
    if check.group == "Keys":
        # These faults can only exist in the target, so there is no source value to show.
        source = '<td class="source none">none expected</td>'
        target = f'<td class="target none">{"none" if check.passed else escape(check.target) + " found"}'
        gap = ""
    else:
        source = f'<td class="source">{escape(check.source)}</td>'
        target = f'<td class="target">{escape(check.target)}'
        gap = "" if check.passed else f'<span class="gap">{escape(check.difference)}</span>'
    symbol, meaning = ("=", "matches") if check.passed else ("≠", "does not match")
    name = check.name[0].upper() + check.name[1:]
    row = "<tr>" if check.passed else '<tr class="differs">'
    return (f'{row}<th scope="row" class="name">{escape(name)}</th>'
            f'{source}<td class="verdict"><span role="img" aria-label="{meaning}">{symbol}</span></td>'
            f"{target}{gap}</td></tr>")


def _breakable(name: str) -> str:
    """Let a narrow screen break a database name at its punctuation, not inside a word."""
    return escape(name).replace("/", "/<wbr>").replace(".", "<wbr>.")


def ledger_html(result: Reconciliation, target_label: str) -> str:
    body = []
    for group, checks in groupby(result.checks, key=lambda c: c.group):
        body.append(f'<tr class="group"><th scope="rowgroup" colspan="2">{escape(GROUP_TITLES[group])}</th>'
                    '<td class="verdict"></td><td></td></tr>')
        body += [_row(check) for check in checks]
    return ('<table class="ledger"><thead><tr><td class="name"></td>'
            f'<th scope="col" class="source"><b>PostgreSQL</b><span>{_breakable(result.source)}</span></th>'
            '<td class="verdict"></td>'
            f'<th scope="col" class="target"><b>{escape(target_label)}</b>'
            f"<span>{_breakable(result.target)}</span></th></tr></thead>"
            f'<tbody>{"".join(body)}</tbody></table>')
