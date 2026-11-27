# PayLink Requirements Pack

**Version:** Phase 1 – Final  
**Project:** PayLink bill-payment and digital-wallet backend  
**Source of truth:** *PayLink Year Work Project - Student Brief*

## 1. Problem summary

PayLink is an Egyptian bill-payment service, similar to Fawry or Vodafone Cash. Customers pay electricity, water, mobile top-up, and internet bills through the mobile app or an agent terminal. The backend must let customers fund and inspect a wallet, inquire about bills, see fees and totals before paying, and make payments safely. A payment involves identity and limit checks, fee calculation, fraud checks, reserving the full total, calling a biller, recording the outcome, notifying the customer, and later reconciling PayLink's records with biller settlement data.

The main business risk is an incorrect money outcome: duplicate requests must not cause duplicate charges, balances must not become negative, failed payments must release their holds, and a timeout must remain **Unknown** until later evidence establishes whether the biller received the payment. PayLink must integrate billers with different protocols and failure behavior while isolating each integration so new billers can be added without changing unrelated modules.

## 2. Stakeholders and actors

| Stakeholder / actor | Goals and responsibilities |
|---|---|
| Customer | Register, use a wallet, browse billers, inquire and pay bills, see payment history, receive notifications, and request a refund where eligible. |
| Agent | Accept a customer's bill payment at a PayLink terminal; receive commission when the payment completes. |
| Biller organization | Answer bill inquiries, accept or refuse payments, and, where applicable, send asynchronous callbacks or settlement data. |
| PayLink administrator / operations | Manage billers and services; configure fees, limits, promotions, and account settings; review operational totals. |
| Support employee | Search full payment histories, block/unblock accounts, investigate reconciliation differences, and approve refund requests. |
| PayLink business and engineering teams | Protect customer trust and money, keep the service available, maintain auditability, and extend the system safely. |
| SMS/push/email providers | Deliver notifications and report failures so retries can be performed. |
| Course staff (instructor and TAs) | Review the team's tagged repository and Phase 1 report. |

Internal PayLink modules such as payment processing and fraud checks are not external actors. The biller and notification services are external systems.

## 3. Scope and business rules

### In scope

- Customer accounts and verification levels; wallets, ledger entries, holds, top-ups, and refunds.
- Biller/service catalog and each service's required input fields and amount limits.
- Bill inquiry, fee calculation, payment orchestration, idempotency, biller adapters, callbacks, notifications, and reconciliation.
- Admin configuration and audit logs; support payment search and account controls.
- At least three live/mock integrations with different formats: ElectroCo (REST/JSON), AquaCo (SOAP-style XML over HTTP), and TopUpNet (asynchronous REST/JSON). NetCo's batch flow is optional.

### Fixed business rules from the brief

| Rule | Required value / behavior |
|---|---|
| Daily limits | Basic account: 5,000 EGP; verified account: 30,000 EGP. |
| Single payment | Minimum 5 EGP; maximum 10,000 EGP. |
| Electricity and water fee | Fixed 2.50 EGP. |
| Mobile top-up fee | 1.5% of the amount, minimum 1 EGP. |
| Internet fee | Tiered: 2 EGP up to 200 EGP; 4 EGP above 200 EGP. |
| Promotion | Fee is 0 for one chosen biller during configurable start/end dates. |
| Agent commission | 40% of service fee, credited to agent wallet only when payment completes. |
| Velocity | More than 5 payments in 60 seconds from one account blocks it for 10 minutes. |
| Live biller timeout | 10 seconds; payment becomes Unknown. |
| Unknown retries | Re-query after 1, 5, and 15 minutes (up to 3 times), then wait for reconciliation. |
| Notification retry | Retry a failed SMS/email 3 times, then mark it undelivered. |
| Money representation | Use exact decimal types; never floating point. |

### Payment state transitions from Section 2.5

Only these transitions are allowed:

| From | Event | To |
|---|---|---|
| Initiated | Fraud checks pass and wallet has enough funds | FundsHeld |
| Initiated | Fraud check fails or funds are insufficient | Rejected |
| FundsHeld | Request sent to biller | SentToBiller |
| SentToBiller | Biller confirms | Completed |
| SentToBiller | Biller refuses | Failed |
| SentToBiller | No answer before timeout | Unknown |
| Unknown | Biller later confirms (callback, retry, or settlement file) | Completed |
| Unknown | Biller later refuses, or reconciliation finds no payment | Failed |
| Failed | Hold released to wallet | Refunded |

Completed, Rejected, and Refunded are final. Unknown is not automatically refunded: return funds only after the system is sure the biller did not receive payment. The brief does not list a transition from Completed to Refunded; the optional FR-27 customer refund request therefore needs a carefully defined refund/ledger workflow and must not silently alter the required payment state machine.

## 4. Functional requirements as user stories

The brief requires at least 25 user stories and prohibits removing any source requirement marked Must. This pack includes one story for each of FR-1 through FR-28. Each story retains the source priority and ID, and each acceptance criterion uses Given/When/Then.

### US-01 — Register with basic verification (FR-1, Must)

**As a customer, I want to register at the basic verification level so that I can start using PayLink.**

- **Given** valid registration details, **when** I submit registration, **then** PayLink creates my customer account with basic verification.
- **Given** my account is basic, **when** PayLink checks my daily payment limit, **then** the 5,000 EGP basic-account limit applies.

### US-02 — Upgrade verification (FR-2, Should)

**As a customer, I want to upgrade my verification level so that I can use the higher payment limit.**

- **Given** I satisfy the team's approved verification rules, **when** my upgrade is approved, **then** PayLink marks my account verified.
- **Given** my account is verified, **when** PayLink checks my daily limit, **then** the 30,000 EGP verified-account limit applies.

### US-03 — View wallet and transaction history (FR-3, Must)

**As a customer, I want to view my available and held wallet balances and transaction history so that I can understand my funds and activity.**

- **Given** I have a wallet, **when** I request its balance, **then** PayLink displays available and held amounts separately.
- **Given** ledger entries exist for my wallet, **when** I view transaction history, **then** PayLink displays the recorded movements and their payment references.

### US-04 — Top up a wallet (FR-4, Must)

**As a customer, I want to top up my wallet through simulated card or agent cash so that I can fund bill payments.**

- **Given** a supported simulated card or agent-cash top-up is accepted, **when** PayLink records it, **then** the wallet is credited through a ledger entry.
- **Given** the simulated top-up fails, **when** PayLink handles the failure, **then** no successful credit is recorded or displayed.

### US-05 — Derive balances from ledger (FR-5, Must)

**As a customer, I want every wallet balance change recorded in a ledger so that the displayed balance can be explained and audited.**

- **Given** a top-up, hold, charge, release, refund, or other balance movement occurs, **when** PayLink commits it, **then** it creates a corresponding ledger entry.
- **Given** a wallet has ledger entries, **when** PayLink calculates its balance, **then** it derives the balance from those entries instead of overwriting a balance value directly.

### US-06 — Manage billers and services (FR-6, Must)

**As an administrator, I want to add, edit, and disable billers and their services so that PayLink's catalog reflects available payment services.**

- **Given** an authorized administrator supplies valid biller/service data, **when** they add or edit it, **then** PayLink saves the updated catalog information.
- **Given** a biller or service is disabled, **when** a customer browses or attempts to use it, **then** it is unavailable for new inquiries/payments while its stored history remains accessible.

### US-07 — Browse billers and required fields (FR-7, Must)

**As a customer, I want to browse available billers and see each service's required input fields so that I can provide the right account details.**

- **Given** active billers and services exist, **when** I browse the catalog, **then** PayLink lists them.
- **Given** I select a service, **when** I inspect its details, **then** PayLink displays its configured required inputs, such as meter number or phone number.

### US-08 — Inquire about a bill and total (FR-8, Must)

**As a customer, I want to inquire about a bill and see its amount, fee, and total before paying so that I can decide whether to continue.**

- **Given** I submit valid biller-specific inquiry fields, **when** the biller returns an amount, **then** PayLink displays the bill amount, applicable fee, and payable total before payment.
- **Given** inquiry details are invalid or the biller returns an error, **when** the inquiry ends, **then** PayLink reports the failure and does not show an unverified amount as payable.

### US-09 — Pay a bill from wallet (FR-9, Must)

**As a customer, I want to pay an inquired bill from my wallet so that the biller receives the payment.**

- **Given** I confirm the amount and total, **when** I submit payment, **then** PayLink validates the request, checks funds and fraud/limits, and holds the total before calling the biller.
- **Given** the biller confirms payment, **when** PayLink processes the confirmation, **then** the payment completes and the hold is finalized as a charge.
- **Given** the biller refuses, **when** PayLink processes the refusal, **then** the payment fails and the hold is released.

### US-10 — Make payment requests idempotent (FR-10, Must)

**As a customer, I want a repeated request with the same idempotency key to return the original result so that a retry cannot charge me twice.**

- **Given** a payment request has already been processed with an idempotency key, **when** the same request is submitted again with that key, **then** PayLink returns the original payment/result and creates no second charge or payment.
- **Given** a key is reused with request data that conflicts with the original, **when** PayLink validates it, **then** PayLink rejects the conflicting reuse without creating another charge.

### US-11 — Enforce the payment state machine (FR-11, Must)

**As a PayLink operator, I want each payment to follow only the defined lifecycle transitions so that its status and money movements remain consistent.**

- **Given** a payment is in a lifecycle state, **when** an event occurs, **then** PayLink permits only the corresponding transition listed in Section 2.5 of the brief.
- **Given** an event would cause any other transition, **when** PayLink receives it, **then** the transition is rejected and the payment state and balances remain unchanged.

### US-12 — Hold funds before biller call and release on failure (FR-12, Must)

**As a customer, I want PayLink to reserve funds before contacting the biller and release them after a definitive failure so that I am not charged for an unpaid bill.**

- **Given** a payment passes checks and the wallet has enough funds, **when** PayLink sends it to a biller, **then** the payment total is already held and unavailable for another spend.
- **Given** the biller definitively refuses, **when** PayLink records the failure, **then** it releases the hold through a ledger movement.
- **Given** the payment is Unknown, **when** PayLink awaits evidence, **then** it keeps the hold and does not automatically release it.

### US-13 — Resolve timed-out payments (FR-13, Must)

**As a customer, I want a timed-out payment to be marked Unknown and re-queried so that PayLink does not wrongly charge or refund me.**

- **Given** a live biller has not answered within 10 seconds, **when** the request times out, **then** PayLink sets the payment to Unknown, informs the customer it is being processed, and retains the hold.
- **Given** the payment remains Unknown, **when** retry scheduling runs, **then** PayLink re-queries after 1, 5, and 15 minutes up to three times before awaiting reconciliation.
- **Given** a later response establishes success or failure, **when** PayLink handles it, **then** it transitions the payment according to Section 2.5 and applies the matching ledger action.

### US-14 — Accept and deduplicate TopUpNet callbacks (FR-14, Must)

**As a PayLink operator, I want to accept asynchronous TopUpNet callbacks and ignore duplicates so that delayed results resolve payments only once.**

- **Given** a valid callback matches a pending payment, **when** PayLink processes it, **then** it records the callback result and advances the payment using an allowed state transition.
- **Given** the same callback is delivered more than once, **when** PayLink processes a duplicate, **then** it has no second effect on payment state, wallet ledger, commission, or notifications.

### US-15 — Integrate at least three billers (FR-15, Must)

**As a PayLink product owner, I want integrations for ElectroCo, AquaCo, and TopUpNet so that customers can pay different services through their required protocols.**

- **Given** a customer selects electricity, water, or mobile top-up, **when** PayLink invokes the relevant integration, **then** it supports ElectroCo REST/JSON, AquaCo SOAP-style XML over HTTP, and TopUpNet asynchronous REST/JSON behavior respectively.
- **Given** AquaCo rejects a payment above the bill amount, **when** PayLink handles the response, **then** it records the refusal and follows the failure/hold-release rules.
- **Given** TopUpNet first acknowledges acceptance and later calls back, **when** PayLink processes both parts, **then** the final result is resolved through the callback without treating initial acceptance as final completion.
- **Given** NetCo batch integration is not implemented, **when** the minimum billers are evaluated, **then** the three required integrations above still satisfy FR-15.

### US-16 — Calculate fees, promotions, and commissions (FR-16, Must)

**As a customer, I want the service fee to follow the configured biller rules and promotions so that I see the correct total before paying.**

- **Given** an electricity or water bill, **when** PayLink calculates its fee outside a promotion, **then** the service fee is 2.50 EGP.
- **Given** a mobile top-up amount, **when** PayLink calculates its fee outside a promotion, **then** it uses 1.5% of the amount with a minimum fee of 1 EGP.
- **Given** an internet bill, **when** PayLink calculates its fee outside a promotion, **then** it charges 2 EGP up to 200 EGP and 4 EGP above 200 EGP.
- **Given** a payment is for the chosen promotional biller during the configured start/end dates, **when** PayLink calculates the fee, **then** the fee is 0.
- **Given** an agent-assisted payment completes, **when** PayLink records settlement, **then** it credits the agent with 40% of the service fee; it does not credit commission before completion.

### US-17 — Pay through an agent (FR-17, Should)

**As an agent, I want to submit a bill payment on a customer's behalf so that the customer can pay at an agent terminal.**

- **Given** an agent submits a valid payment for a customer, **when** PayLink processes it, **then** the payment follows the same inquiry, fee, fraud, hold, biller, and state rules as a customer-initiated payment.
- **Given** the agent-assisted payment completes, **when** its commission is settled, **then** the agent receives the configured commission for that completed payment.

### US-18 — Enforce payment limits (FR-18, Must)

**As a customer, I want payments exceeding the single-payment or daily limit rejected with a clear reason so that I understand why a payment cannot proceed.**

- **Given** a requested payment is below 5 EGP or above 10,000 EGP, **when** PayLink validates it, **then** PayLink rejects it and returns a clear single-payment-limit reason.
- **Given** a payment would exceed the applicable daily limit (5,000 EGP basic or 30,000 EGP verified), **when** PayLink validates it, **then** PayLink rejects it with a clear daily-limit reason and does not call the biller or hold funds.

### US-19 — Apply velocity blocking (FR-19, Should)

**As a PayLink risk operator, I want accounts with excessive payment velocity blocked temporarily so that suspicious bursts are limited.**

- **Given** an account makes more than five payments within 60 seconds, **when** PayLink evaluates velocity, **then** it blocks that account for 10 minutes.
- **Given** the 10-minute block is active, **when** the account attempts a payment, **then** PayLink rejects it with a clear blocked-account reason.
- **Given** the block period expires, **when** PayLink evaluates the account, **then** it no longer rejects payments solely because of that expired block.

### US-20 — Search full payment history by reference (FR-20, Must)

**As a support employee, I want to search for a payment by reference and see its full history so that I can investigate customer issues.**

- **Given** a payment reference exists, **when** I search for it, **then** PayLink displays the payment details, status, and chronological state/money-movement history.
- **Given** no payment matches a reference, **when** I search, **then** PayLink reports no match without exposing another customer's payment data.

### US-21 — Block and unblock accounts (FR-21, Should)

**As a support employee, I want to block or unblock an account so that support can apply an approved account restriction.**

- **Given** an authorized support employee blocks an account, **when** the action is saved, **then** PayLink prevents new payments from that account and records the admin action in the audit log.
- **Given** an authorized support employee unblocks a blocked account, **when** the action is saved, **then** PayLink removes the block and records who made the change and when.

### US-22 — Notify customers on completion and failure (FR-22, Must)

**As a customer, I want an SMS and push message when my payment completes or fails so that I know its outcome.**

- **Given** a payment reaches Completed or Failed, **when** PayLink handles the final outcome, **then** it sends both an SMS and a push notification with the payment result.
- **Given** the payment is Unknown, **when** PayLink handles the timeout, **then** it tells the customer the payment is still being processed and does not describe it as a final success or failure.

### US-23 — Retry failed notifications (FR-23, Should)

**As a PayLink operator, I want failed SMS/email notifications retried and then marked undelivered so that delivery failures are visible.**

- **Given** an SMS or email delivery attempt fails, **when** the retry policy runs, **then** PayLink retries it three times.
- **Given** all three retries fail, **when** the final retry result is recorded, **then** PayLink marks the message undelivered and retains its delivery history.

### US-24 — Edit fees and limits without redeployment (FR-24, Should)

**As an administrator, I want to change fee and limit configuration without redeploying so that approved policy updates can take effect safely.**

- **Given** an authorized administrator submits a valid fee or limit change, **when** they save it, **then** PayLink stores and applies the new configuration without a software redeployment.
- **Given** a configuration change is made, **when** it is saved, **then** PayLink records the administrator action in the audit log.

### US-25 — Audit money movements and admin actions (FR-25, Must)

**As a PayLink auditor, I want every money movement and administrator action recorded so that financial and configuration changes are accountable.**

- **Given** any money movement or admin action occurs, **when** PayLink commits it, **then** the audit log records who performed/initiated it, when it occurred, and why, with a reference to the affected entity.
- **Given** an audit record is written, **when** a user views payment history, **then** the record is linked to the relevant payment or account without allowing ordinary users to alter it.

### US-26 — Reconcile settlement files (FR-26, Should)

**As a support employee, I want a daily reconciliation report from settlement files so that mismatches between PayLink and billers can be investigated.**

- **Given** a biller settlement file is available, **when** the daily reconciliation runs, **then** PayLink compares the file with its payment records.
- **Given** a settlement entry and PayLink record differ or a payment is missing, **when** reconciliation completes, **then** the daily report flags the difference with enough references for support review.

### US-27 — Request a refund for completed payment (FR-27, Could)

**As a customer, I want to request a refund for a completed payment so that support can review an eligible refund.**

- **Given** a payment is Completed, **when** I submit a refund request, **then** PayLink records the request for support review and does not immediately return funds.
- **Given** support approves the request, **when** PayLink applies the refund, **then** it records the decision and wallet movement in the audit log and ledger.
- **Given** support rejects the request, **when** PayLink records the decision, **then** it leaves the completed payment's money movement unchanged and informs the customer of the decision.

### US-28 — View daily operational totals (FR-28, Could)

**As an administrator, I want daily totals for payments, fees, commissions, and failures by biller so that I can monitor PayLink operations.**

- **Given** payment activity exists for a day, **when** an administrator requests the daily summary, **then** PayLink reports payment totals, fees earned, commissions paid, and failures grouped by biller.
- **Given** a biller has no activity for that day, **when** the summary is generated, **then** its counts and amounts are shown as zero rather than omitted ambiguously.

## 5. Non-functional requirements

The brief asks the team to select and measure at least six NFRs and expects the six below. The target and verification evidence are stated so the report/CI can demonstrate them.

| ID | Quality | Measurable target | Verification evidence | Priority |
|---|---|---|---|---|
| NFR-1 | Correctness | Zero double charges and zero negative balances in concurrency and duplicate-request tests. | Automated concurrent-payment and repeated-idempotency tests. | Must |
| NFR-2 | Performance | Sustain 100 payments per second for 1 minute against mock billers. | Load-test result recording throughput and duration. | Must |
| NFR-3 | Resilience | An outage of one biller does not stop payments to other billers. | Integration test with one unavailable mock biller and another healthy mock biller. | Must |
| NFR-4 | Modifiability | Adding a biller touches only the Biller Integration module and configuration. | Change review/diff for an added mock biller and existing integration regression tests. | Must |
| NFR-5 | Auditability | 100% of money movements have an audit record containing who, when, and why. | Automated audit completeness check over all money-movement test cases. | Must |
| NFR-6 | Testability | At least 70% line coverage on domain logic, measured in CI. | Coverage report produced by the GitHub Actions workflow. | Must |

## 6. Technical and design constraints to carry forward

These requirements inform architecture and later phases; they do not change the functional stories above.

- **Chosen and fixed for this project:** Python 3 with FastAPI. This satisfies the brief's language/framework choice requirement; keep this stack fixed after Phase 1.
- Use a relational database with at least 10 tables and store schema migrations in the repository.
- Document at least 20 REST endpoints with OpenAPI, plus one asynchronous flow.
- Apply at least five design patterns for real reasons; suggested patterns include Adapter/Factory for billers, Strategy for fees, State for payment lifecycle, Chain of Responsibility for fraud checks, Observer for notifications, and Command for retries.
- Design a layered or hexagonal modular monolith in Phase 1. In Phase 2, evolve at least Notifications and Reconciliation to event-driven/service-based style and document the decision in an ADR.
- Provide a Dockerfile for each runnable component and one Compose file to start the application, database, and mock billers.
- Provide GitHub Actions to build, lint, test, report coverage, build images, and deploy the stack locally.
- The backend requires unit tests, API/database integration tests, and at least one automated test for each of the eight hard cases in Section 2.7.

## 7. Ambiguities, questions, and decisions

The brief supplies the fixed money rules, biller behaviors, and payment transitions. The items below are implementation details that the brief does not fully specify. They do not change or override any source requirement. The team will finalize implementation choices during detailed design; items needing course interpretation should be confirmed with the instructor/TA. Until then, the status is explicitly deferred rather than treated as a new requirement.

| ID | Ambiguity / question | Current decision or status |
|---|---|---|
| A-1 | Which registration fields and proof/validation steps are required for basic and verified accounts? | Deferred to detailed design; confirm the accepted identity fields and verification procedure with the instructor/TA before implementation. |
| A-2 | What authentication and role authorization protect customer, agent, admin, and support endpoints? | Deferred to detailed design; select the authentication mechanism and role-permission matrix, then document them before implementing protected endpoints. |
| A-3 | What exact request/response contract should the simulated card and agent-cash top-up flows use? | Deferred to integration design; define and document the simulated card and agent-cash request/response contracts before implementation. |
| A-4 | What transaction-history fields, sort order, and date/pagination filters are required? | Deferred to API design; define the displayed fields, ordering, pagination, and filters in the API specification. |
| A-5 | Is the customer fee promotion applied before or after any biller-specific amount validation, and how are start/end boundaries interpreted? | Fixed by source: one selected biller has a zero fee during the configured period. Deferred clarification: confirm whether the start and end instants are inclusive; record the agreed boundary rule. |
| A-6 | What are exact biller-specific request/response fields, signature rules, callback authentication, and error-code mappings? | Deferred to integration design; define each biller's field schemas, error mappings, and callback authentication while preserving the protocols and behaviors specified in the brief. |
| A-7 | How should refunds of completed payments be represented without adding an unapproved transition to the Section 2.5 payment state machine? | Provisional design decision: model the request/approval as a separate refund workflow and ledger movement; do not add a Completed-to-Refunded transition to the required payment state machine unless the instructor/TA explicitly approves it. |
| A-8 | Which roles may view audit records and what retention period applies? | Deferred to security/design review; define audit-record viewing permissions and retention policy, then document them before implementation. |
| A-9 | How should daily limits count Unknown payments, and when are held funds included in daily totals? | Deferred clarification; propose counting held/Unknown payments against the daily limit to avoid overspending, but confirm this interpretation with the instructor/TA before implementation. |
| A-10 | What timezone and exact daily cutoff define a “day” for daily limits and reconciliation? | Proposed project convention: use Africa/Cairo local time for daily limits and reconciliation; confirm the daily cutoff with the instructor/TA and document the final rule. |

## 8. Traceability and review checklist

| Source requirement group | Stories |
|---|---|
| Account and wallet: FR-1 to FR-5 | US-01 to US-05 |
| Biller catalog and inquiry: FR-6 to FR-8 | US-06 to US-08 |
| Payment safety and lifecycle: FR-9 to FR-14 | US-09 to US-14 |
| Integrations and fees: FR-15 to FR-17 | US-15 to US-17 |
| Limits and support: FR-18 to FR-21 | US-18 to US-21 |
| Notifications and administration: FR-22 to FR-25 | US-22 to US-25 |
| Reconciliation and optional reporting/refunds: FR-26 to FR-28 | US-26 to US-28 |

**Before tagging Phase 1:** confirm FR-1 to FR-28 and their source priorities are preserved; every story has Given/When/Then criteria; deferred implementation questions have an owner and are resolved or explicitly carried into the next phase; any proposed interpretation requiring instructor approval is confirmed; the six NFR targets have planned test/report evidence; all six required diagrams agree with this pack and have editable source in `docs/design/`; and this requirements pack is present as both Markdown and PDF.
