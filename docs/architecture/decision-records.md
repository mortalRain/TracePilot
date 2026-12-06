# Agent decisions

- PostgreSQL is the shared task and investigation ledger. The Worker owns graph execution. The API handles submissions and reads.
- Lease tokens fence all data changes. The read-only graph can replay after a worker crash without publishing duplicate terminal events.
- Keep the existing postgres account and Agent volume. Alembic schema creation preserves pgvector and registered data.
- Keep model integration and real telemetry out of this milestone. DeepSeek-V4.1-Flash is reserved for the approved later model integration.
- Runtime and test images use separate build targets with the same lock and pinned base. Test fixtures stay outside the deployed image.
- Agent startup requires explicit service names. The default storefront stack remains stopped during Agent runtime validation.
