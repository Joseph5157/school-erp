# ADR 0030: an active or retired fee structure is history.
#
# A structure starts as a draft. It may move to active, and an active one may only move to
# retired with nothing else changed. Charges are added, changed or removed on drafts only.

from django.db import migrations

STRUCTURE = "Only a draft fee structure can be changed."
LINE = "Charges can be changed only on a draft fee structure."

_ACTIVE_TO_RETIRED = (
    "NEW.status = 'RETIRED' AND NEW.academic_year_id = OLD.academic_year_id "
    "AND NEW.class_grade_id = OLD.class_grade_id AND NEW.created_by_id = OLD.created_by_id "
    "AND NEW.created_at = OLD.created_at AND NEW.activated_at = OLD.activated_at "
    "AND NEW.activated_by_id = OLD.activated_by_id"
)
_NOT_DRAFT = "(SELECT status FROM fees_feestructure WHERE id = {row}.structure_id) <> 'DRAFT'"


def _sqlite_trigger(name, event, table, condition, message):
    return (
        f"CREATE TRIGGER {name} BEFORE {event} ON {table} WHEN {condition} "
        f"BEGIN SELECT RAISE(ABORT, '{message}'); END;"
    )


SQLITE = [
    _sqlite_trigger("fees_structure_insert", "INSERT", "fees_feestructure",
                    "NEW.status <> 'DRAFT'", STRUCTURE),
    _sqlite_trigger("fees_structure_update", "UPDATE", "fees_feestructure",
                    "OLD.status = 'RETIRED' "
                    f"OR (OLD.status = 'ACTIVE' AND NOT ({_ACTIVE_TO_RETIRED})) "
                    "OR (OLD.status = 'DRAFT' AND NEW.status = 'RETIRED')", STRUCTURE),
    _sqlite_trigger("fees_structure_delete", "DELETE", "fees_feestructure",
                    "OLD.status <> 'DRAFT'", STRUCTURE),
    _sqlite_trigger("fees_line_insert", "INSERT", "fees_feestructureline",
                    _NOT_DRAFT.format(row="NEW"), LINE),
    _sqlite_trigger("fees_line_update", "UPDATE", "fees_feestructureline",
                    f"{_NOT_DRAFT.format(row='OLD')} OR {_NOT_DRAFT.format(row='NEW')}", LINE),
    _sqlite_trigger("fees_line_delete", "DELETE", "fees_feestructureline",
                    _NOT_DRAFT.format(row="OLD"), LINE),
]
SQLITE_REVERSE = [
    f"DROP TRIGGER IF EXISTS fees_{table}_{event};"
    for table in ("structure", "line")
    for event in ("insert", "update", "delete")
]


def _raise(message):
    return (
        "RAISE EXCEPTION USING ERRCODE = 'integrity_constraint_violation', "
        f"MESSAGE = '{message}';"
    )


POSTGRES = [
    f"""
    CREATE OR REPLACE FUNCTION fees_structure_guard() RETURNS trigger AS $$
    BEGIN
        IF TG_OP = 'INSERT' THEN
            IF NEW.status <> 'DRAFT' THEN {_raise(STRUCTURE)} END IF;
            RETURN NEW;
        END IF;
        IF TG_OP = 'DELETE' THEN
            IF OLD.status <> 'DRAFT' THEN {_raise(STRUCTURE)} END IF;
            RETURN OLD;
        END IF;
        IF OLD.status = 'RETIRED'
           OR (OLD.status = 'ACTIVE' AND NOT COALESCE({_ACTIVE_TO_RETIRED}, FALSE))
           OR (OLD.status = 'DRAFT' AND NEW.status = 'RETIRED')
        THEN {_raise(STRUCTURE)} END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "CREATE TRIGGER fees_structure_guard BEFORE INSERT OR UPDATE OR DELETE ON fees_feestructure "
    "FOR EACH ROW EXECUTE FUNCTION fees_structure_guard();",
    # FOR SHARE makes a charge change wait for an activation in progress, and the reverse.
    f"""
    CREATE OR REPLACE FUNCTION fees_line_guard() RETURNS trigger AS $$
    DECLARE parent_status text;
    BEGIN
        IF TG_OP <> 'INSERT' THEN
            SELECT status INTO parent_status FROM fees_feestructure
                WHERE id = OLD.structure_id FOR SHARE;
            IF parent_status <> 'DRAFT' THEN {_raise(LINE)} END IF;
        END IF;
        IF TG_OP <> 'DELETE' THEN
            SELECT status INTO parent_status FROM fees_feestructure
                WHERE id = NEW.structure_id FOR SHARE;
            IF parent_status <> 'DRAFT' THEN {_raise(LINE)} END IF;
            RETURN NEW;
        END IF;
        RETURN OLD;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "CREATE TRIGGER fees_line_guard BEFORE INSERT OR UPDATE OR DELETE ON fees_feestructureline "
    "FOR EACH ROW EXECUTE FUNCTION fees_line_guard();",
]
POSTGRES_REVERSE = [
    "DROP TRIGGER IF EXISTS fees_structure_guard ON fees_feestructure;",
    "DROP FUNCTION IF EXISTS fees_structure_guard();",
    "DROP TRIGGER IF EXISTS fees_line_guard ON fees_feestructureline;",
    "DROP FUNCTION IF EXISTS fees_line_guard();",
]


def forwards(apps, schema_editor):
    pg = schema_editor.connection.vendor == "postgresql"
    for statement in POSTGRES if pg else SQLITE:
        schema_editor.execute(statement, params=None)


def backwards(apps, schema_editor):
    pg = schema_editor.connection.vendor == "postgresql"
    for statement in POSTGRES_REVERSE if pg else SQLITE_REVERSE:
        schema_editor.execute(statement, params=None)


class Migration(migrations.Migration):
    dependencies = [("fees", "0001_initial")]

    operations = [migrations.RunPython(forwards, backwards)]
