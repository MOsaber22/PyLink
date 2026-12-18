"""Batch payment submission and capture writes within their transactions."""

from alembic import op

revision = "0007_payment_round_trips"
down_revision = "0006_wallet_round_trips"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION paylink_send_payment(
            p_quote bigint, p_wallet bigint, p_key text, p_reference text,
            p_created_at timestamptz, p_states text[]
        ) RETURNS text LANGUAGE plpgsql VOLATILE AS $$
        DECLARE
            quote_details payment_quotes%ROWTYPE;
            wallet_result text;
            sent_payment_id bigint;
        BEGIN
            SELECT * INTO STRICT quote_details FROM payment_quotes WHERE quote_id = p_quote;
            SELECT held.result INTO wallet_result FROM paylink_wallet_reserve(
                p_wallet, p_reference, quote_details.total, quote_details.actor_id
            ) AS held;
            IF wallet_result <> 'ok' THEN
                RETURN wallet_result;
            END IF;

            INSERT INTO payments (
                quote_id, customer_id, wallet_id, idempotency_key, reference, status, created_at
            ) VALUES (
                p_quote, quote_details.customer_id, p_wallet, p_key, p_reference,
                p_states[array_length(p_states, 1)], p_created_at
            ) RETURNING payment_id INTO sent_payment_id;

            INSERT INTO payment_transitions (payment_id, status)
            SELECT sent_payment_id, steps.status
            FROM unnest(p_states) WITH ORDINALITY AS steps(status, position)
            ORDER BY steps.position;
            RETURN 'ok';
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION paylink_capture_payment(
            p_payment bigint, p_previous_status text, p_biller_reference text
        ) RETURNS TABLE (result text, payment_row payments) LANGUAGE plpgsql VOLATILE AS $$
        DECLARE
            wallet_result text;
            settled_payment payments%ROWTYPE;
            details record;
        BEGIN
            SELECT p.wallet_id, p.reference, q.actor_id, q.fee, q.commission INTO details
            FROM payments p JOIN payment_quotes q USING (quote_id)
            WHERE p.payment_id = p_payment AND p.status = p_previous_status
            FOR UPDATE OF p;
            IF NOT FOUND THEN
                RETURN QUERY SELECT 'state_conflict'::text, NULL::payments;
                RETURN;
            END IF;

            SELECT finished.result INTO wallet_result FROM paylink_wallet_finish(
                details.wallet_id, details.reference, details.actor_id, true, 'Biller confirmed payment'
            ) AS finished;
            IF wallet_result <> 'ok' THEN
                RETURN QUERY SELECT wallet_result, NULL::payments;
                RETURN;
            END IF;

            UPDATE payments
            SET status = 'Completed', reason = NULL,
                biller_reference = COALESCE(p_biller_reference, biller_reference)
            WHERE payment_id = p_payment RETURNING * INTO settled_payment;

            WITH transition AS (
                INSERT INTO payment_transitions (payment_id, status)
                VALUES (p_payment, 'Completed') RETURNING transition_id
            )
            INSERT INTO payment_events (transition_id)
            SELECT transition_id FROM transition;

            INSERT INTO payment_settlements (payment_id, fee_income, agent_commission)
            VALUES (p_payment, details.fee, details.commission);

            IF details.fee > 0 THEN
                INSERT INTO audit_logs (actor_user_id, action, target_type, target_id, reason)
                VALUES (details.actor_id, 'recognize_fee', 'payment', p_payment,
                    'Service fee earned on biller confirmation');
            END IF;
            RETURN QUERY SELECT 'ok'::text, settled_payment;
        END
        $$
    """)


def downgrade() -> None:
    op.execute("DROP FUNCTION paylink_capture_payment(bigint, text, text)")
    op.execute(
        "DROP FUNCTION paylink_send_payment(bigint, bigint, text, text, timestamptz, text[])"
    )
