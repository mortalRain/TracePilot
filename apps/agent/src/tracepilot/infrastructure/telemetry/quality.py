from typing import Literal, cast

from tracepilot.domain.evidence import Severity, TraceEvidence


def span_priority(span: TraceEvidence, target: str) -> int:
    if span.parent_span_id is None:
        return 0
    if span.service_name == target and span.span_kind == "SERVER":
        return 1
    if span.status_code == "ERROR":
        return 2
    if span.http_status is not None and span.http_status >= 500:
        return 3
    return 4


def select_spans(spans: list[TraceEvidence], target: str, maximum: int) -> list[TraceEvidence]:
    ordered = sorted(
        spans,
        key=lambda span: (
            span_priority(span, target),
            -span.duration_ms,
            span.trace_id,
            span.span_id,
        ),
    )
    identities = {(span.trace_id, span.span_id): span for span in ordered}
    parents = {
        (span.trace_id, span.parent_span_id)
        for span in ordered
        if (parent := identities.get((span.trace_id, span.parent_span_id or "")))
        and parent.service_name != span.service_name
    }
    dependencies = [
        span
        for span in ordered
        if (span.trace_id, span.span_id) in parents
        or (
            (parent := identities.get((span.trace_id, span.parent_span_id or "")))
            and parent.service_name != span.service_name
        )
        or span.span_kind in {"SERVER", "CLIENT", "PRODUCER", "CONSUMER"}
    ]
    critical = sum(span_priority(span, target) < 4 for span in ordered)
    longest_cutoff = min(maximum, critical + max(1, (maximum - critical) // 2))
    selected: dict[tuple[str, str], TraceEvidence] = {}
    for group in (ordered[:longest_cutoff], dependencies, ordered):
        for span in group:
            if len(selected) >= maximum:
                return list(selected.values())
            selected.setdefault((span.trace_id, span.span_id), span)
    return list(selected.values())


def structured_log_fields(
    labels: dict[str, object],
) -> tuple[dict[Literal["flags"], int], Severity | None]:
    # Both fields were observed on the frozen Checkout OTLP stream. Only a byte and a finite enum survive.
    flags = labels.get("flags")
    if isinstance(flags, str) and flags.isascii() and flags.isdecimal() and len(flags) <= 3:
        flags = int(flags)
    safe: dict[Literal["flags"], int] = (
        {"flags": flags} if type(flags) is int and 0 <= flags <= 255 else {}
    )
    level = labels.get("detected_level")
    if isinstance(level, str) and level.upper() in {
        "TRACE",
        "DEBUG",
        "INFO",
        "WARN",
        "ERROR",
        "FATAL",
    }:
        return safe, cast(Severity, level.upper())
    return safe, None
