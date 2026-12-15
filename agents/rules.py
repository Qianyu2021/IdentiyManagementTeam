"""evaluate the `when` text of an access rule against a context dict."""
import re

USUAL = re.compile(r"login\.(location|device) is not a usual (?:location|device) for the customer$")


def _clause(clause, ctx):
    clause = clause.strip()
    m = USUAL.match(clause)
    if m:
        login = ctx.get("login")
        if not login:
            return False
        usual = (ctx.get("customer") or {}).get(f"usual_{m.group(1)}s") or []
        return login.get(m.group(1)) not in usual
    m = re.match(r"(\w+)\.(\w+) is not (\S+)$", clause)
    if m:
        return str((ctx.get(m.group(1)) or {}).get(m.group(2))) != m.group(3)
    m = re.match(r"(\w+)\.(\w+) is (\S+(?: or \S+)*)$", clause)
    if m:
        values = m.group(3).split(" or ")
        return str((ctx.get(m.group(1)) or {}).get(m.group(2))) in values
    return None


def eval_condition(when, ctx):
    """True/False when every clause is understood, None when any clause is unknown."""
    results = [_clause(c, ctx) for c in when.split(" and ")]
    if any(r is None for r in results):
        return None
    return all(results)
