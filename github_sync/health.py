"""Deterministic calculations over project-scoped, persisted observations.

Task velocity reflects current persisted completion state, not a historical event ledger.
Reopened and deleted tasks may therefore disappear from historical counts.
"""
from datetime import datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.utils import timezone
from zoneinfo import ZoneInfo

WEIGHTS = {"task_velocity": 20, "pr_health": 25, "ci_stability": 25,
           "deploy_frequency": 15, "documentation_coverage": 15}
TERMINAL = {"success", "failure", "timed_out", "startup_failure", "neutral", "action_required"}
FAILURES = {"failure", "timed_out", "startup_failure"}
GITHUB_TYPES = {"PR_REVIEW_DELAY", "CI_FAILURE_RATE", "INACTIVITY"}


def valid_date(value, now):
    return value is not None and timezone.is_aware(value) and value <= now


def signal(name, score, reason_code, evidence, reason):
    return {"id": name, "weight": WEIGHTS[name], "score": score,
            "available": score is not None, "reason_code": reason_code,
            "reason": reason[:255], "evidence": evidence}


def weighted_score(signals):
    available = [item for item in signals.values() if item["available"]]
    weight = sum(item["weight"] for item in available)
    if not weight:
        return {"score": None, "label": None, "available_weight": 0,
                "insufficient_data": True, "signals": signals}
    raw = sum(Decimal(str(item["score"])) * item["weight"] for item in available) / weight
    score = float(raw.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    label = "Healthy" if score >= 80 else "Needs attention" if score >= 60 else "At risk"
    if weight < 50:
        label = None
    return {"score": score, "label": label, "available_weight": weight,
            "insufficient_data": len(available) != len(WEIGHTS), "signals": signals}


def task_velocity(task_count, completions, now):
    current = sum(now - timedelta(days=7) <= date <= now for date in completions if valid_date(date, now))
    historical = sum(now - timedelta(days=35) <= date < now - timedelta(days=7)
                     for date in completions if valid_date(date, now))
    return task_velocity_counts(task_count, current, historical)


def task_velocity_counts(task_count, current, historical):
    baseline = Decimal(historical) / 4
    evidence = {"task_count": task_count, "current_count": current,
                "historical_count": historical, "previous_weekly_average": float(baseline)}
    if not task_count or not historical:
        code = "NO_TASKS" if not task_count else "NO_HISTORICAL_BASELINE"
        return signal("task_velocity", None, code, evidence, "No usable prior weekly completion baseline.")
    score = min(Decimal(100), Decimal(current) / baseline * 100)
    return signal("task_velocity", float(score), "CALCULATED", evidence,
                  f"{current} completions this week versus {baseline} per prior week.")


def pr_health(prs, now, github_available):
    if not github_available:
        return signal("pr_health", None, "GITHUB_DATA_UNAVAILABLE", {}, "GitHub observations are unavailable or stale.")
    valid = [p for p in prs if valid_date(p["created_at"], now)]
    open_prs = [p for p in valid if p["state"] == "open"]
    young = sum(now - p["created_at"] <= timedelta(hours=72) for p in open_prs)
    age_score = Decimal(young) * 100 / len(open_prs) if open_prs else None
    eligible = [p for p in valid if valid_date(p["first_review_at"], now) and p["first_review_at"] >= p["created_at"]
                or p["state"] == "open" and now - p["created_at"] > timedelta(hours=72)
                and valid_date(p["review_checked_at"], now) and p["review_checked_at"] >= p["created_at"] + timedelta(hours=72)
                and p["first_review_at"] is None]
    timely = sum(valid_date(p["first_review_at"], now) and p["first_review_at"] >= p["created_at"]
                 and p["first_review_at"] - p["created_at"] <= timedelta(hours=72) for p in eligible)
    review_score = Decimal(timely) * 100 / len(eligible) if eligible else None
    components = [x for x in (age_score, review_score) if x is not None]
    evidence = {"open_pr_count": len(open_prs), "young_open_count": young,
                "age_score": float(age_score) if age_score is not None else None,
                "review_eligible_count": len(eligible), "timely_review_count": timely,
                "review_score": float(review_score) if review_score is not None else None,
                "age_unavailable_reason": None if open_prs else "NO_OPEN_PRS",
                "review_unavailable_reason": None if eligible else "NO_CONFIRMED_REVIEW_SAMPLE",
                "partial_data": len(components) == 1}
    score = float(sum(components) / len(components)) if components else None
    return signal("pr_health", score, "CALCULATED" if components else "NO_ELIGIBLE_PRS", evidence,
                  f"{len(open_prs)} open PRs and {len(eligible)} review-eligible PRs.")


def eligible_runs(runs, now, days):
    return [r for r in runs if r["status"] == "completed" and r["conclusion"] in TERMINAL
            and valid_date(r["ended_at"], now) and r["ended_at"] >= now - timedelta(days=days)]


def ci_stability(runs, now, github_available):
    if not github_available:
        return signal("ci_stability", None, "GITHUB_DATA_UNAVAILABLE", {}, "GitHub observations are unavailable or stale.")
    eligible = eligible_runs(runs, now, 14)
    successes = sum(r["conclusion"] == "success" for r in eligible)
    evidence = {"eligible_count": len(eligible), "successful_count": successes,
                "excluded_count": len(runs) - len(eligible), "timestamp_source": "GitHub updated_at at completion"}
    score = float(Decimal(successes) * 100 / len(eligible)) if len(eligible) >= 3 else None
    return signal("ci_stability", score, "CALCULATED" if score is not None else "INSUFFICIENT_CI_SAMPLE",
                  evidence, f"{successes} successful runs among {len(eligible)} eligible runs.")


def deployment_frequency(record_count, successful_days, window_start, window_end, now):
    evidence = {"successful_production_days": successful_days,
                "window_start": window_start.isoformat(),
                "window_end_exclusive": window_end.isoformat(),
                "as_of": now.isoformat(), "source": "MANUAL"}
    if not record_count:
        return signal("deploy_frequency", None, "DEPLOYMENT_TRACKING_NOT_STARTED", evidence,
                      "No deployments have been recorded manually.")
    return signal("deploy_frequency", min(100, successful_days * 25), "CALCULATED", evidence,
                  f"Successful production deployments were recorded manually on {successful_days} UTC days in the last 30 days.")


def all_signals(task_count, completions, prs, runs, now, github_available):
    as_of = now.astimezone(dt_timezone.utc)
    window_end = as_of.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    signals = {"task_velocity": task_velocity(task_count, completions, now),
               "pr_health": pr_health(prs, now, github_available),
               "ci_stability": ci_stability(runs, now, github_available),
               "deploy_frequency": deployment_frequency(0, 0, window_end - timedelta(days=30), window_end, as_of),
               "documentation_coverage": signal("documentation_coverage", None, "DOCUMENTATION_MAPPING_UNAVAILABLE", {}, "API requests have no explicit document mapping.")}
    return weighted_score(signals)


def all_signals_from_counts(task_count, current, historical, prs, runs, now, github_available):
    result = all_signals(0, [], prs, runs, now, github_available)
    result["signals"]["task_velocity"] = task_velocity_counts(task_count, current, historical)
    return weighted_score(result["signals"])


def detect(task_rows, prs, runs, activity_times, now, github_available):
    observed = {}
    availability = {"task_deadline": "AVAILABLE", "pr_review_delay": "AVAILABLE" if github_available else "GITHUB_DATA_UNAVAILABLE",
                    "ci_failure_rate": "AVAILABLE" if github_available else "GITHUB_DATA_UNAVAILABLE",
                    "inactivity": "AVAILABLE" if github_available else "GITHUB_DATA_UNAVAILABLE"}
    local_tz = ZoneInfo(settings.TIME_ZONE)
    for task in task_rows:
        if task["status"] == "DONE" or task["due_date"] is None:
            continue
        deadline = timezone.make_aware(datetime.combine(task["due_date"] + timedelta(days=1), time.min), local_tz)
        if deadline > now + timedelta(hours=48):
            continue
        overdue = deadline <= now
        number = task["number"]
        observed[f"TASK_DEADLINE:{task['id']}"] = ("TASK_DEADLINE", "HIGH" if overdue else "MEDIUM",
            f"Task #{number} deadline is {'overdue' if overdue else 'within 48 hours'}.", {"task_id": str(task["id"])})
    if github_available:
        if any(p["state"] == "open" and valid_date(p["created_at"], now)
               and now - p["created_at"] > timedelta(hours=72)
               and p["first_review_at"] is None
               and (not valid_date(p["review_checked_at"], now)
                    or p["review_checked_at"] < p["created_at"] + timedelta(hours=72)) for p in prs):
            availability["pr_review_delay"] = "PARTIAL_REVIEW_OBSERVATIONS"
        for pr in prs:
            if pr["state"] != "open" or not valid_date(pr["created_at"], now) or now - pr["created_at"] <= timedelta(hours=72):
                continue
            if pr["first_review_at"] is None and valid_date(pr["review_checked_at"], now) and pr["review_checked_at"] >= pr["created_at"] + timedelta(hours=72):
                observed[f"PR_REVIEW_DELAY:{pr['number']}"] = ("PR_REVIEW_DELAY", "MEDIUM",
                    f"PR #{pr['number']} has no first review after 72 hours.", {"pr_number": pr["number"]})
        recent = eligible_runs(runs, now, 1)
        failures = sum(r["conclusion"] in FAILURES for r in recent)
        if len(recent) < 3:
            availability["ci_failure_rate"] = "INSUFFICIENT_CI_SAMPLE"
        if len(recent) >= 3 and Decimal(failures) / len(recent) > Decimal("0.4"):
            rate = float(Decimal(failures) * 100 / len(recent))
            observed["CI_FAILURE_RATE"] = ("CI_FAILURE_RATE", "HIGH",
                f"CI explicit failures: {failures}/{len(recent)} ({rate:.2f}%).", {})
        latest = max((date for date in activity_times if valid_date(date, now)), default=None)
        if latest is None:
            availability["inactivity"] = "NO_RELIABLE_ACTIVITY"
        elif now - latest >= timedelta(days=5):
            observed["INACTIVITY"] = ("INACTIVITY", "MEDIUM",
                "No activity in synced GitHub observations for at least 5 days.", {})
    return observed, availability
