# ADR 0002 · Assign payment and wallet data ownership

**Status:** Accepted for Accounts and Wallet and Payment Processing.

## Options

1. **Allow both modules to update the shared financial tables directly.** Queries and joins are simple, but each entry point would need to reproduce wallet locking, exact balance checks, and audit behavior.
2. **Keep one PostgreSQL database with a writer for each group of tables.** Wallet controls its ledger, holds, balances, and movement audits. Payment Processing controls quotes, payment states, state history, fee settlement, and payment events. Calls into Wallet participate in the caller's transaction.

## Decision

Use the second option. Payment Processing sends reservation, capture, release, and commission commands to Wallet. It uses the PayLink payment reference to tie movements to the payment. Wallet derives balances from ledger deltas and keeps the lock and audit behavior in its own module.

## Consequences

A failed payment transaction rolls back both modules' uncommitted writes. Foreign keys protect local references, so splitting the modules into separate databases later would require explicit event and consistency contracts. Future modules should use payment status and event interfaces or the support query rather than writing directly to these tables.
