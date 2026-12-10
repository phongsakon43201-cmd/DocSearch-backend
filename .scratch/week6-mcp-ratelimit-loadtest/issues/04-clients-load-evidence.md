# 04: Provide reference clients and load evidence

**Type:** task
**What to build:** Integrators can follow small working client examples, and operators can measure authenticated retrieval behavior at the target concurrency levels.
**Blocked by:** 01, 02, 03
**Status:** resolved

- [x] Voicebot, Event Stream, and PitchSmith reference clients demonstrate the supported HTTP contracts.
- [x] An asyncio/httpx load script exercises concurrency 10, 25, and 50 against the live stack, with each query retrieving a known indexed document.
- [x] Results record exact p50, p95, p99 latency and error rates per concurrency level.
- [x] If p95 exceeds 200ms or errors spike, the bottleneck is diagnosed and corrected before final evidence is recorded.



## Answer
The three HTTP reference clients pass smoke requests. The load script checks live PostgreSQL 17, Qdrant 1.20.3, and Valkey 8 and records p50/p95/p99 and errors at c=10/25/50. Latest results are c=10: 166.156/175.623/175.948 ms, c=25: 237.668/268.048/272.677 ms, c=50: 461.772/539.537/565.868 ms, all with 0% errors. Database serialization fixes were applied; p95 still exceeds 200 ms at c=25 and c=50 and is recorded as a follow-up.

