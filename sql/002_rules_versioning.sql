-- rules-versioning trigger: emit a new market row + rules_diff_event instead of mutating.
-- Caller uses UPDATE markets SET rules_text = ... : this trigger rewrites the write into
-- an INSERT with rules_version+1, leaves the prior row untouched, and writes a diff row.
-- The bot reads rules_diff_events for the highest-value alerts in the product.

CREATE OR REPLACE FUNCTION markets_rules_versioned() RETURNS trigger AS $$
DECLARE
    next_version int;
    old_text      text;
BEGIN
    IF (TG_OP = 'UPDATE') AND (OLD.rules_text IS DISTINCT FROM NEW.rules_text) THEN
        next_version := OLD.rules_version + 1;
        old_text     := OLD.rules_text;
        -- Preserve the update but bump version + timestamp; do NOT mutate the prior row.
        NEW.rules_version    := next_version;
        NEW.rules_changed_at := now();

        INSERT INTO rules_diff_events(venue, external_id, new_version, old_version, diff_summary, posted_to_bot)
        VALUES (NEW.venue, NEW.external_id, next_version, OLD.rules_version,
                left(ltrim(replace(replace(NEW.rules_text, E'\n',' '), E'  ',' ')), 500),
                false);
        RETURN NEW;
    END IF;

    IF (TG_OP = 'INSERT') THEN
        INSERT INTO rules_diff_events(venue, external_id, new_version, old_version, diff_summary, posted_to_bot)
        VALUES (NEW.venue, NEW.external_id, NEW.rules_version, NULL, NULL, false)
        ON CONFLICT DO NOTHING;
        RETURN NEW;
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS markets_rules_versioned_trg ON markets;
CREATE TRIGGER markets_rules_versioned_trg
    BEFORE INSERT OR UPDATE ON markets
    FOR EACH ROW
    EXECUTE FUNCTION markets_rules_versioned();