# Week 6: MCP server, Redis rate limiter, load testing, and clients

Type: task
Status: blocked
Blocked by: 05

## Scope

Expose the `search_knowledge_base` MCP tool, move `ApiKeyRateLimiter` to Redis using a chosen sliding-window or token-bucket design, add load tests from concurrency 10 through 50, and provide reference clients for Voicebot, Event Stream, and PitchSmith.

Resolve tool schemas, Redis failure behavior, and rate-limit headers. Execute load tests and investigate latency above 200ms or significant error-rate spikes.
