"""Group wallet ledger and audit writes within the existing transaction."""

from alembic import op

revision = "0006_wallet_round_trips"
down_revision = "0005_account_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE FUNCTION paylink_wallet_movement(
            p_wallet bigint, p_kind text, p_reference text, p_available numeric,
            p_held numeric, p_actor bigint, p_reason text
        ) RETURNS void LANGUAGE sql AS $$
            WITH movement AS (
                INSERT INTO ledger_entries
                    (wallet_id, kind, reference, available_delta, held_delta)
                VALUES (p_wallet, p_kind, p_reference, p_available, p_held)
                RETURNING ledger_entry_id
            )
            INSERT INTO audit_logs
                (actor_user_id, action, target_type, target_id, reason, ledger_entry_id)
            SELECT p_actor, p_kind, 'wallet', p_wallet, p_reason, ledger_entry_id
            FROM movement;
        $$
    """)
    op.execute("""
        CREATE FUNCTION paylink_wallet_reserve(
            p_wallet bigint, p_reference text, p_amount numeric, p_actor bigint
        ) RETURNS TABLE (result text, reservation holds) LANGUAGE plpgsql VOLATILE AS $$
        DECLARE
            current_hold holds%ROWTYPE;
        BEGIN
            PERFORM 1 FROM wallets WHERE wallet_id = p_wallet FOR UPDATE;
            IF NOT FOUND THEN
                RETURN QUERY SELECT 'wallet_missing'::text, NULL::holds;
                RETURN;
            END IF;

            SELECT * INTO current_hold
            FROM holds WHERE wallet_id = p_wallet AND payment_reference = p_reference;
            IF FOUND THEN
                RETURN QUERY SELECT
                    CASE WHEN current_hold.amount = p_amount THEN 'ok' ELSE 'amount_conflict' END,
                    current_hold;
                RETURN;
            END IF;

            -- Take the balance snapshot after acquiring the wallet lock.
            IF (SELECT COALESCE(sum(available_delta), 0)
                FROM ledger_entries WHERE wallet_id = p_wallet) < p_amount THEN
                RETURN QUERY SELECT 'insufficient'::text, NULL::holds;
                RETURN;
            END IF;

            INSERT INTO holds (wallet_id, payment_reference, amount)
            VALUES (p_wallet, p_reference, p_amount) RETURNING * INTO current_hold;
            PERFORM paylink_wallet_movement(p_wallet, 'hold', p_reference, -p_amount, p_amount,
                p_actor, 'Reserved funds for payment');
            RETURN QUERY SELECT 'ok'::text, current_hold;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION paylink_wallet_finish(
            p_wallet bigint, p_reference text, p_actor bigint, p_capture boolean, p_reason text
        ) RETURNS TABLE (result text, reservation holds) LANGUAGE plpgsql VOLATILE AS $$
        DECLARE
            current_hold holds%ROWTYPE;
            desired_status text := CASE WHEN p_capture THEN 'captured' ELSE 'released' END;
        BEGIN
            PERFORM 1 FROM wallets WHERE wallet_id = p_wallet FOR UPDATE;
            IF NOT FOUND THEN
                RETURN QUERY SELECT 'wallet_missing'::text, NULL::holds;
                RETURN;
            END IF;
            SELECT * INTO current_hold
            FROM holds WHERE wallet_id = p_wallet AND payment_reference = p_reference;
            IF NOT FOUND THEN
                RETURN QUERY SELECT 'hold_missing'::text, NULL::holds;
                RETURN;
            END IF;
            IF current_hold.status = desired_status THEN
                RETURN QUERY SELECT 'ok'::text, current_hold;
                RETURN;
            END IF;
            IF current_hold.status <> 'held' THEN
                RETURN QUERY SELECT 'status_conflict'::text, current_hold;
                RETURN;
            END IF;

            UPDATE holds SET status = desired_status, finalized_at = clock_timestamp()
            WHERE hold_id = current_hold.hold_id RETURNING * INTO current_hold;
            PERFORM paylink_wallet_movement(p_wallet,
                CASE WHEN p_capture THEN 'capture' ELSE 'release' END, p_reference,
                CASE WHEN p_capture THEN 0 ELSE current_hold.amount END,
                -current_hold.amount, p_actor, p_reason);
            RETURN QUERY SELECT 'ok'::text, current_hold;
        END
        $$
    """)


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION paylink_wallet_finish(bigint, text, bigint, boolean, text)"
    )
    op.execute("DROP FUNCTION paylink_wallet_reserve(bigint, text, numeric, bigint)")
    op.execute(
        "DROP FUNCTION paylink_wallet_movement(bigint, text, text, numeric, numeric, bigint, text)"
    )
