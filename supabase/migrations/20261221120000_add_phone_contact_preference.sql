-- Phone number as a third contact method (FR-02, Eren Ünel).
-- Apply after 20261221090000_add_request_groups.sql.
--
-- A participant can now choose to share a phone number with the other participant of a loan,
-- besides sharing the campus e-mail or meeting at the pickup location. The number is personal
-- data, so the schema stores it only while "phone" is the chosen method: choosing another method
-- removes it. The application shows it only to the other participant of an open loan, like the
-- e-mail, and removes it when the account is closed.
--
-- Numbers are stored normalized in E.164 form (+ country code + number, at most 15 digits), for
-- example +905321234567. The application turns inputs such as "0532 123 45 67" into that form.
-- Existing rows have no number and another method, so they satisfy the new constraints.

ALTER TABLE public.contact_preference
    ADD COLUMN phone_number VARCHAR(16),
    DROP CONSTRAINT contact_preference_contact_method_check,
    ADD CONSTRAINT contact_preference_contact_method_check
        CHECK (contact_method IN ('campus_email', 'at_pickup', 'phone')),
    ADD CONSTRAINT contact_preference_phone_number_check
        CHECK (phone_number ~ '^\+[1-9][0-9]{7,14}$'),
    -- A number exactly when the method is "phone".
    ADD CONSTRAINT contact_preference_phone_required_check
        CHECK ((contact_method = 'phone') = (phone_number IS NOT NULL));

-- A waiting registration carries the same choice until the account is created.
ALTER TABLE public.pending_registration
    ADD COLUMN phone_number VARCHAR(16),
    DROP CONSTRAINT pending_registration_contact_method_check,
    ADD CONSTRAINT pending_registration_contact_method_check
        CHECK (contact_method IN ('campus_email', 'at_pickup', 'phone')),
    ADD CONSTRAINT pending_registration_phone_number_check
        CHECK (phone_number ~ '^\+[1-9][0-9]{7,14}$'),
    ADD CONSTRAINT pending_registration_phone_required_check
        CHECK ((contact_method = 'phone') = (phone_number IS NOT NULL));
