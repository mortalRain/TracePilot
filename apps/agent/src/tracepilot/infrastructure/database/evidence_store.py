from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tracepilot.domain.evidence import EVIDENCE, EvidenceRecord, LogEvidence, TraceEvidence
from tracepilot.domain.models import DiagnosticReport, RealSource
from tracepilot.infrastructure.database.schema import EvidenceRow


class EvidenceStore:
    @staticmethod
    def write(
        session: AsyncSession, report: DiagnosticReport, records: Sequence[EvidenceRecord]
    ) -> None:
        run_id = report.context.run_id
        unique: dict[str, EvidenceRecord] = {}
        for record in records:
            item = EVIDENCE.validate_python(record.model_dump())
            if item.run_id != run_id:
                raise ValueError("Evidence refers to another run")
            prior = unique.setdefault(item.fingerprint, item)
            if prior != item:
                raise ValueError("Conflicting evidence fingerprint")
        expected = {(item.evidence_id, item.source, item.fingerprint) for item in unique.values()}
        refs = {
            (ref.evidence_id, ref.source, ref.reference_id)
            for ref in report.evidence_refs
            if ref.source != "fixture"
        }
        if expected != refs:
            raise ValueError("Report references do not match persisted evidence")
        for seq, item in enumerate(unique.values(), 1):
            session.add(
                EvidenceRow(
                    evidence_id=item.evidence_id,
                    run_id=run_id,
                    seq=seq,
                    source=item.source,
                    evidence_type=item.evidence_type,
                    observed_at=item.observed_at,
                    service_name=item.service_name,
                    trace_id=item.trace_id
                    if isinstance(item, TraceEvidence | LogEvidence)
                    else None,
                    span_id=item.span_id if isinstance(item, TraceEvidence | LogEvidence) else None,
                    fingerprint=item.fingerprint,
                    payload_json=item.model_dump(mode="json"),
                )
            )

    @staticmethod
    async def page(
        session: AsyncSession, run_id: UUID, after: int, limit: int, source: RealSource | None
    ) -> list[tuple[int, EvidenceRecord]]:
        query = select(EvidenceRow).where(EvidenceRow.run_id == run_id, EvidenceRow.seq > after)
        if source is not None:
            query = query.where(EvidenceRow.source == source)
        rows = await session.scalars(query.order_by(EvidenceRow.seq).limit(limit))
        return [(row.seq, EVIDENCE.validate_python(row.payload_json)) for row in rows]
