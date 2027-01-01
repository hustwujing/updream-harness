-- Run as the owner after migration, only in the dedicated Vela catalog database.
BEGIN;
DO $$
BEGIN
  IF current_database() <> 'sandbox_harness_ali_reference'
     OR current_user <> 'sandbox_harness_ali_reference_owner' THEN
    RAISE EXCEPTION 'reference_authority_mismatch';
  END IF;
END $$;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO sandbox_harness_ali_reference, sandbox_harness_ali_reference_import;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC, sandbox_harness_ali_reference, sandbox_harness_ali_reference_import;
GRANT SELECT ON reference_members, reference_snapshots, reference_versions, reference_terms
    TO sandbox_harness_ali_reference;
GRANT SELECT, INSERT ON reference_members, reference_snapshots, reference_versions, reference_terms, reference_revocations
    TO sandbox_harness_ali_reference_import;
GRANT UPDATE(active) ON reference_snapshots TO sandbox_harness_ali_reference_import;
GRANT UPDATE(revoked) ON reference_versions TO sandbox_harness_ali_reference_import;
GRANT UPDATE(through_version) ON reference_revocations TO sandbox_harness_ali_reference_import;
GRANT UPDATE(version), DELETE ON reference_members TO sandbox_harness_ali_reference_import;
COMMIT;
