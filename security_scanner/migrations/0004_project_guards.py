"""Enforce project equality even on bulk writes, without copying project IDs."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("security_scanner", "0003_finding_ambiguous_scan_comparison_and_more")]

    operations = [
        migrations.RunSQL(
            """
            CREATE FUNCTION security_scanner_check_link() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE expected uuid;
                    actual uuid;
            BEGIN
                SELECT project_id INTO expected FROM security_scanner_remediation
                    WHERE id = NEW.remediation_id FOR SHARE;
                IF TG_TABLE_NAME = 'security_scanner_tasklink' THEN
                    SELECT project_id INTO actual FROM workspaces_task WHERE id = NEW.task_id FOR SHARE;
                ELSE
                    SELECT project_id INTO actual FROM security_scanner_scan WHERE id = NEW.scan_id FOR SHARE;
                END IF;
                IF expected IS NULL OR actual IS DISTINCT FROM expected THEN
                    RAISE EXCEPTION 'Invalid remediation project' USING ERRCODE = '23514';
                END IF;
                RETURN NEW;
            END $$;
            CREATE TRIGGER check_remediation_task BEFORE INSERT OR UPDATE OF task_id, remediation_id
                ON security_scanner_tasklink FOR EACH ROW EXECUTE FUNCTION security_scanner_check_link();
            CREATE TRIGGER check_remediation_finding BEFORE INSERT OR UPDATE OF scan_id, remediation_id
                ON security_scanner_finding FOR EACH ROW WHEN (NEW.remediation_id IS NOT NULL)
                EXECUTE FUNCTION security_scanner_check_link();

            CREATE FUNCTION security_scanner_check_move() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF TG_TABLE_NAME = 'workspaces_task' THEN
                    IF NOT EXISTS (SELECT FROM security_scanner_tasklink WHERE task_id = OLD.id) THEN
                        RETURN NEW;
                    END IF;
                END IF;
                RAISE EXCEPTION 'Cannot move security records between projects' USING ERRCODE = '23514';
            END $$;
            CREATE TRIGGER check_linked_task_move BEFORE UPDATE OF project_id ON workspaces_task
                FOR EACH ROW WHEN (OLD.project_id IS DISTINCT FROM NEW.project_id)
                EXECUTE FUNCTION security_scanner_check_move();
            CREATE TRIGGER check_scan_move BEFORE UPDATE OF project_id ON security_scanner_scan
                FOR EACH ROW WHEN (OLD.project_id IS DISTINCT FROM NEW.project_id)
                EXECUTE FUNCTION security_scanner_check_move();
            CREATE TRIGGER check_remediation_move BEFORE UPDATE OF project_id ON security_scanner_remediation
                FOR EACH ROW WHEN (OLD.project_id IS DISTINCT FROM NEW.project_id)
                EXECUTE FUNCTION security_scanner_check_move();
            """,
            """
            DROP TRIGGER check_linked_task_move ON workspaces_task;
            DROP TRIGGER check_scan_move ON security_scanner_scan;
            DROP TRIGGER check_remediation_move ON security_scanner_remediation;
            DROP TRIGGER check_remediation_finding ON security_scanner_finding;
            DROP TRIGGER check_remediation_task ON security_scanner_tasklink;
            DROP FUNCTION security_scanner_check_move();
            DROP FUNCTION security_scanner_check_link();
            """,
        )
    ]
