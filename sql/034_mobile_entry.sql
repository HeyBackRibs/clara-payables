ALTER TABLE public.payments
    DROP CONSTRAINT payments_entry_channel_check,
    ADD CHECK (entry_channel IN ('web', 'mobile'));
ALTER TABLE public.payment_drafts
    ADD COLUMN entry_channel text NOT NULL DEFAULT 'web' CHECK (entry_channel IN ('web', 'mobile'));

CREATE TRIGGER preserve_origin BEFORE UPDATE ON public.payments FOR EACH ROW
    WHEN ((OLD.entry_channel, OLD.supersedes_payment_id) IS DISTINCT FROM
          (NEW.entry_channel, NEW.supersedes_payment_id)) EXECUTE FUNCTION public.reject_mutation();
CREATE TRIGGER preserve_origin BEFORE UPDATE ON public.payment_drafts FOR EACH ROW
    WHEN (OLD.entry_channel IS DISTINCT FROM NEW.entry_channel) EXECUTE FUNCTION public.reject_mutation();

-- A replacement follows the original payment, not the surface used to retry it.
-- Drafts created already linked (batch submission or legacy review) follow their payment.
CREATE FUNCTION public.inherit_payment_origin() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    origin_id text;
BEGIN
    -- Do not normalize invalid input past the column constraints.
    IF NEW.entry_channel IS NULL OR NEW.entry_channel NOT IN ('web', 'mobile') THEN
        RETURN NEW;
    END IF;
    IF TG_TABLE_NAME = 'payments' THEN
        origin_id := NEW.supersedes_payment_id;
    ELSE
        origin_id := NEW.payment_id;
    END IF;
    SELECT entry_channel INTO NEW.entry_channel FROM public.payments
    WHERE company_id = NEW.company_id AND payment_id = origin_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Missing origin payment' USING ERRCODE = '23503';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER inherit_origin BEFORE INSERT ON public.payments FOR EACH ROW
    WHEN (NEW.supersedes_payment_id IS NOT NULL) EXECUTE FUNCTION public.inherit_payment_origin();
CREATE TRIGGER inherit_origin BEFORE INSERT ON public.payment_drafts FOR EACH ROW
    WHEN (NEW.payment_id IS NOT NULL) EXECUTE FUNCTION public.inherit_payment_origin();
