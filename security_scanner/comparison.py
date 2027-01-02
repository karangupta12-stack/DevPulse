"""Match only public rule metadata. Never hash source, identifiers or literals."""
from collections import defaultdict
from hashlib import sha256

from .catalog import OPERATIONS, redacted_snippet
from .limits import MAX_FINDINGS
from .models import Finding, Remediation
from .languages import RULESETS, rules_for

RULESET = "python-v1"


def trusted_snippet(row):
    if row.rule_id in rules_for(getattr(row.scan, "language", None)) and row.rule_id.startswith("JS-"):
        rule = rules_for(row.scan.language)[row.rule_id]
        return rule.snippet if row.snippet == rule.snippet else None
    for variant in range(len(OPERATIONS.get(row.rule_id, ())) + 1):
        snippet = redacted_snippet(row.rule_id, variant)
        if row.snippet == snippet:
            return snippet
    return None


def fingerprint(row):
    language = row.scan.language
    if row.rule_id not in rules_for(language):
        return None
    snippet = trusted_snippet(row)
    if snippet:
        return sha256(f"{RULESETS[language]}|{row.rule_id}|{snippet}".encode("ascii")).hexdigest()
    return None


def compare(previous, scan, rows):
    old = list(previous.findings.all()[:MAX_FINDINGS + 1])
    if (previous.language != scan.language or previous.ruleset != scan.ruleset
            or scan.ruleset != RULESETS.get(scan.language)):
        return {"status": "incompatible"}
    if (previous.truncated or scan.truncated or len(old) != previous.finding_count
            or len(old) > MAX_FINDINGS or any(not fingerprint(r) for r in old + rows)):
        return {"status": "incomplete"}

    # The scanner coalesces multiple operations of one rule on a line.
    # A hidden variant might account for any apparent disappearance of that rule.
    uncertain_rules = {r.rule_id for r in old + rows if r.ambiguous}
    groups = defaultdict(lambda: ([], []))
    for side, findings in enumerate((old, rows)):
        for row in findings:
            groups[fingerprint(row)][side].append(row)

    result = {"status": "complete", "persistent": [], "candidates": [], "new": [],
              "no_longer_detected": [], "ambiguous": []}
    for before, after in groups.values():
        prior = [str(row.pk) for row in before]
        current = [str(row.pk) for row in after]
        if max(len(before), len(after)) > 1 or (before or after)[0].rule_id in uncertain_rules:
            result["status"] = "partial"
            result["ambiguous"].append({"previous": prior, "current": current})
        elif before and after:
            result["candidates"].append({"previous": prior[0], "current": current[0]})
        elif after:
            result["new"].extend(current)
        else:
            result["no_longer_detected"].extend(prior)
    return result


def store_findings(scan, findings, previous):
    rows = [Finding(scan=scan, **data) for data in findings]
    if previous:
        scan.comparison = compare(previous, scan, rows)
        scan.save(update_fields=["comparison"])
    groups = []
    for row in rows:
        if not row.remediation_id:
            row.remediation = Remediation(project_id=scan.project_id)
            groups.append(row.remediation)
    Remediation.objects.bulk_create(groups)
    Finding.objects.bulk_create(rows)
