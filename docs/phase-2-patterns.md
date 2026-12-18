# Phase 2 pattern catalogue

The prompt excerpts below come from the team's implementation requests. Before excerpts identify the actual earlier design where available. The fee sketch illustrates the branching alternative discussed during design.

| Pattern | Folder and final entry point |
| --- | --- |
| State | [payment_processing/service.py](../payment_processing/service.py), `State`, `TRANSITIONS`, and `_transition()` |
| Strategy | [payment_processing/policy.py](../payment_processing/policy.py), `FixedFee`, `PercentageFee`, and `TieredFee` |
| Adapter | [biller_integration](../biller_integration), `ElectroCo`, `AquaCo`, and `TopUpNet` |
| Factory | [biller_integration/gateway.py](../biller_integration/gateway.py), `ADAPTERS` and `make_adapter()` |
| Observer | [payment_followup](../payment_followup), `consume_payment_events()` and the two worker handlers |

## State

**Problem:** A delayed or repeated provider response can arrive after another handler has changed the payment.

**Before:** Phase 1 expressed edges as diagram statements such as `Unknown --> Completed : Biller later confirms`. Application code needed to enforce them.

**Prompt excerpt:** “implement student 2's part in our repo now, connect it to the wallet we already built, and run the tests”.

**AI answer:** Use a transition table and funnel terminal provider outcomes through a shared payment result handler.

**Critique and final code:** A transition table by itself can still race across concurrent callbacks. The handler locks the payment row, checks the existing state, and commits the state history and wallet movement together. See `apply_biller_result()` and the duplicate callback tests.

## Strategy

**Problem:** A fixed charge, a percentage with a minimum, and a tiered fee have different calculation rules.

**Before sketch:** A single fee function would branch on `service == "mobile"`, `service == "internet"`, and the fixed-fee services. Each new rule would edit that function.

**Prompt excerpt:** “implement student 2's part in our repo now, connect it to the wallet we already built, and run the tests”.

**AI answer:** Use configurable fixed, percentage, and tiered fee objects with one calculation interface.

**Critique and final code:** Treating a percentage result as an ordinary decimal value throughout the request can round it inconsistently. The policy applies promotions and exact piaster rounding in one place. The quote snapshots the resulting fee and total, which the customer confirms before paying.

## Adapter

**Problem:** ElectroCo returns JSON, AquaCo returns XML, and TopUpNet can acknowledge before providing the final result.

**Before:** The Student 2 dependency returned `DemoElectroCo()`, with a fixed inquiry amount and an immediate confirmation.

**Prompt excerpt:** “implement student 3's part in our repo now, connect the biller adapters to student 2's payment flow, and run the tests”.

**AI answer:** Provide one adapter per provider and translate replies to a common bill or outcome.

**Critique and final code:** A shared string like “accepted” can mean either acknowledgement or confirmation. The TopUpNet adapter explicitly returns pending on acknowledgement. The provider adapters keep protocol and signing details outside the wallet and payment modules.

## Factory

**Problem:** Choosing a provider in the payment service would make every new biller a change to that service.

**Before:** The gateway selected the one in-process adapter by directly calling `DemoElectroCo()`.

**Prompt excerpt:** “connect the biller adapters to student 2's payment flow”.

**AI answer:** Use a registry of constructors selected by the catalog adapter code.

**Critique and final code:** Allowing arbitrary database-supplied network destinations would make catalog administration control outbound HTTP traffic. The factory selects an allowed constructor and a deployment-configured address. Admins manage catalog data and service availability. The fourth-biller test exercises the same payment endpoint through an added registry entry.

## Observer

**Problem:** Notification delivery and settlement review should react to payment outcomes independently.

**Before:** Payment Processing wrote `PaymentEvent(transition_id=record.transition_id)` with the payment. At that stage, the outbox had no notification or reconciliation consumer.

**Prompt excerpt:** “implement student 4's part in our repo now, connect notifications and reconciliation to the payment events, set up Docker Compose and CI, and run the tests without Docker”.

**AI answer:** The initial plan proposed Redis Streams with a separate outbox publisher. The implementation uses a durable PostgreSQL outbox and two consumers.

**Critique and final code:** Both workers need independent replay, and one global published timestamp is insufficient for two durable acknowledgements. The PostgreSQL event bus records each consumer receipt alongside its downstream write. A failed SMS delivery stays in the notification worker's retry queue while the payment remains complete.
