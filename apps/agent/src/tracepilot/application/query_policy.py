from tracepilot.domain.models import PROJECT_SCOPE, SERVICES, RunContext, Signal
from tracepilot.infrastructure.telemetry.port import QuerySpec


def plan_for(context: RunContext) -> list[QuerySpec]:
    if context.project_scope != PROJECT_SCOPE or context.target_service not in SERVICES:
        raise ValueError("Invalid project or service scope")
    limits: tuple[tuple[Signal, int], ...] = (
        ("trace", context.query_budget.traces),
        ("metrics", context.query_budget.metrics),
        ("logs", context.query_budget.logs),
    )
    return [
        QuerySpec(
            signal=signal,
            project_scope=PROJECT_SCOPE,
            service=context.target_service,
            time_range=context.time_range,
            limit=limit,
        )
        for signal, limit in limits
    ]
