"""Read-only recommendation inputs and deterministic rules."""
import uuid

from workspaces.models import Task
from .health_service import freshness, latest_snapshot
from .health import detect
from .models import EngineeringAlert, GitHubConnection, GitHubPullRequest


def evaluate_recommendations(alerts, signal, context, now):
    results = []
    def add(rule, priority, title, explanation, evidence, related=None):
        results.append({"rule_id": rule, "priority": priority, "title": title, "explanation": explanation,
                        "evidence": evidence, "related": (related or [])[:3],
                        "source_computed_at": context["computed_at"], "data_synced_at": context["data_synced_at"],
                        "github_data_fresh": context["github_data_fresh"]})
    if context["snapshot_fresh"]:
        for kind, severity, rule, priority, title, message in (
            ("CI_FAILURE_RATE", "HIGH", "INVESTIGATE_CI_FAILURES", "HIGH", "Investigate CI failures", "A confirmed CI failure-rate alert is open."),
            ("TASK_DEADLINE", "HIGH", "PRIORITIZE_OVERDUE_TASKS", "HIGH", "Prioritize overdue tasks", "Confirmed overdue task alerts need attention."),
            ("PR_REVIEW_DELAY", "MEDIUM", "REVIEW_DELAYED_PRS", "MEDIUM", "Review delayed PRs", "Confirmed pull request review delays need attention."),
            ("TASK_DEADLINE", "MEDIUM", "REVIEW_UPCOMING_DEADLINES", "MEDIUM", "Review upcoming deadlines", "Confirmed approaching task deadlines need attention."),
            ("INACTIVITY", "MEDIUM", "CHECK_ENGINEERING_ACTIVITY", "MEDIUM", "Check engineering activity", "Synced GitHub observations show inactivity; commits cover the default branch."),
        ):
            matches = [a for a in alerts if a["type"] == kind and a["severity"] == severity]
            if matches:
                add(rule, priority, title, message, {"alert_count": len(matches)}, [a["related"] for a in matches if a.get("related")])
        evidence = signal.get("evidence", {}) if isinstance(signal, dict) else {}
        score = signal.get("score") if isinstance(signal, dict) else None
        current, baseline = evidence.get("current_count"), evidence.get("previous_weekly_average")
        if signal.get("available") is True and isinstance(score, (int, float)) and score < 60 and isinstance(current, (int, float)) and isinstance(baseline, (int, float)) and baseline > 0:
            add("REVIEW_TASK_COMPLETION_SLOWDOWN", "MEDIUM", "Review task completion slowdown", "Recent task completions are below the previous weekly average.", {"current_count": current, "previous_weekly_average": baseline, "score": score})
    if not context["connected"] or not context["github_data_fresh"] or context["last_sync_status"] in ("PARTIAL", "FAILED"):
        message = "Ask a workspace administrator to connect a repository." if not context["connected"] else "Ask a workspace administrator to refresh GitHub observations or review the latest sync."
        add("REFRESH_GITHUB_OBSERVATIONS", "LOW", "Refresh GitHub observations", message, {"last_sync_status": context["last_sync_status"], "github_data_fresh": context["github_data_fresh"]})
    return results[:6]


def recommendations(project_id, now):
    snapshot = latest_snapshot(project_id)
    conn = GitHubConnection.objects.filter(project_id=project_id).only("last_sync_status", "last_synced_at", "last_successful_synced_at", "sync_lock_until").first()
    state = freshness(snapshot, conn, now)
    if conn and conn.sync_lock_until and conn.sync_lock_until > now:
        state["github_data_fresh"] = False
    stale_evidence = not state["snapshot_fresh"] or bool(conn and (
        conn.last_sync_status in ("FAILED", "RUNNING") or
        conn.last_synced_at and snapshot and conn.last_synced_at > snapshot.computed_at))
    availability = snapshot.reasons.get("detector_availability", {}) if snapshot else {}
    context = {**state, "computed_at": snapshot.computed_at if snapshot else None,
               "data_synced_at": conn.last_successful_synced_at if conn else None,
               "last_sync_status": conn.last_sync_status if conn else None, "connected": conn is not None}
    rows = list(EngineeringAlert.objects.filter(project_id=project_id, status="OPEN").order_by("type", "fingerprint").values("type", "severity", "metadata", "last_seen")) if snapshot and state["snapshot_fresh"] else []
    task_ids, pr_numbers = set(), set()
    for row in rows:
        meta = row["metadata"] if isinstance(row["metadata"], dict) else {}
        try:
            if isinstance(meta.get("task_id"), str): task_ids.add(uuid.UUID(meta["task_id"]))
        except ValueError:
            pass
        number = meta.get("pr_number")
        if type(number) is int and number > 0: pr_numbers.add(number)
    tasks = {str(t["id"]): t for t in Task.objects.filter(project_id=project_id, id__in=task_ids).values("id", "number", "status", "due_date", "updated_at")}
    prs = {p["number"]: p for p in GitHubPullRequest.objects.filter(project_id=project_id, number__in=pr_numbers).values("id", "number", "state", "created_at", "first_review_at", "review_checked_at")}
    observed, _ = detect(list(tasks.values()), list(prs.values()), [], [], now, True)
    confirmed = []
    detectors = {"CI_FAILURE_RATE": "ci_failure_rate", "PR_REVIEW_DELAY": "pr_review_delay", "INACTIVITY": "inactivity", "TASK_DEADLINE": "task_deadline"}
    for row in rows:
        kind = row["type"]
        if row["last_seen"] != snapshot.computed_at or availability.get(detectors.get(kind, "")) != "AVAILABLE": continue
        if kind != "TASK_DEADLINE" and (not state["github_data_fresh"] or stale_evidence): continue
        meta = row["metadata"] if isinstance(row["metadata"], dict) else {}
        if kind == "TASK_DEADLINE":
            task = tasks.get(meta.get("task_id"))
            if not task or f"TASK_DEADLINE:{task['id']}" not in observed: continue
            row["severity"] = observed[f"TASK_DEADLINE:{task['id']}"][1]
            row["related"] = {"task_id": str(task["id"]), "task_number": task["number"]}
        if kind == "PR_REVIEW_DELAY":
            pr = prs.get(meta.get("pr_number"))
            if not pr or f"PR_REVIEW_DELAY:{pr['number']}" not in observed: continue
            row["related"] = {"pr_id": str(pr["id"]), "pr_number": pr["number"]}
        confirmed.append(row)
    return {"evaluated_at": now, "as_of": snapshot.computed_at if snapshot else None,
            "data_synced_at": context["data_synced_at"], "context": context,
            "recommendations": evaluate_recommendations(confirmed, snapshot.breakdown.get("task_velocity", {}) if snapshot else {}, context, now),
            "limitations": ["STALE_GITHUB_EVIDENCE"] if stale_evidence else []}
