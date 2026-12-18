# ADR 0001 · Start with a modular monolith

**Status:** Accepted for the initial Phase 2 payment flow.

## Options

1. **Modular monolith with PostgreSQL.** Accounts and Wallet and Payment Processing share a runtime and can update their records in one database transaction. Domain interfaces keep integration code replaceable. The API has a shared deployment and failure boundary.
2. **Separate Wallet and Payment services.** Independent deployment and scaling give each service its own runtime boundary. Holds, settlement, and audit then require durable cross-service coordination and compensation when one service is temporarily unavailable.

## Decision

Use the modular monolith for wallet-funded payments. Keep network calls outside the database transaction. An outbox provides a durable handoff for asynchronous consumers while the core payment flow remains in the monolith.

## Consequences

Requests for one wallet serialize during balance changes. Different wallets can proceed concurrently. External calls can fail independently through the adapter interface. Tests can swap a single adapter and exercise the existing payment and wallet transactions. The full stack still needs its performance and availability measurements before the team reports them.
