# ADR 0030: an active or retired fee structure is history.
#
# A structure starts as a draft. It may move to active, and an active one may only move to
# retired with nothing else changed. Charges are added, changed or removed on drafts only. A fee
# head's name is fixed once an active or retired structure uses it. The charges of one instalment
# share one due date.

from django.db import migrations

STRUCTURE = "Only a draft fee structure can be changed."
LINE = "Charges can be changed only on a draft fee structure."
DATE = "All charges in an instalment share one due date."
HEAD = "A fee head used by an active or retired structure cannot be renamed."

_KEPT = ("academic_year_id", "class_grade_id", "created_by_id", "created_at",
         "activated_at", "activated_by_id")


def _active_to_retired(same):
    """`same` is the database's NULL-safe equality, so an empty column is compared too."""
    return " AND ".join(["NEW.status = 'RETIRED'", *(f"NEW.{c} {same} OLD.{c}" for c in _KEPT)])


_HEAD_IN_USE = (
    "EXISTS (SELECT 1 FROM fees_feestructureline l JOIN fees_feestructure s "
    "ON s.id = l.structure_id WHERE l.head_id = OLD.id AND s.status <> 'DRAFT')"
)
_NOT_DRAFT = "(SELECT status FROM fees_feestructure WHERE id = {row}.structure_id) <> 'DRAFT'"


_OTHER_DATE = (
    "EXISTS (SELECT 1 FROM fees_feestructureline WHERE structure_id = NEW.structure_id "
    "AND LOWER(instalment_name) = LOWER(NEW.instalment_name) AND due_date <> NEW.due_date{extra})"
)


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
                    f"OR (OLD.status = 'ACTIVE' AND NOT ({_active_to_retired('IS')})) "
                    "OR (OLD.status = 'DRAFT' AND NEW.status = 'RETIRED')", STRUCTURE),
    _sqlite_trigger("fees_structure_delete", "DELETE", "fees_feestructure",
                    "OLD.status <> 'DRAFT'", STRUCTURE),
    _sqlite_trigger("fees_line_insert", "INSERT", "fees_feestructureline",
                    _NOT_DRAFT.format(row="NEW"), LINE),
    _sqlite_trigger("fees_line_update", "UPDATE", "fees_feestructureline",
                    f"{_NOT_DRAFT.format(row='OLD')} OR {_NOT_DRAFT.format(row='NEW')}", LINE),
    _sqlite_trigger("fees_line_delete", "DELETE", "fees_feestructureline",
                    _NOT_DRAFT.format(row="OLD"), LINE),
    _sqlite_trigger("fees_line_date_insert", "INSERT", "fees_feestructureline",
                    _OTHER_DATE.format(extra=""), DATE),
    _sqlite_trigger("fees_line_date_update", "UPDATE", "fees_feestructureline",
                    _OTHER_DATE.format(extra=" AND id <> OLD.id"), DATE),
    _sqlite_trigger("fees_head_rename", "UPDATE OF name", "fees_feehead",
                    f"NEW.name <> OLD.name AND {_HEAD_IN_USE}", HEAD),
]
SQLITE_REVERSE = [
    f"DROP TRIGGER IF EXISTS fees_{table}_{event};"
    for table in ("structure", "line")
    for event in ("insert", "update", "delete")
] + [
    f"DROP TRIGGER IF EXISTS fees_{name};"
    for name in ("head_rename", "line_date_insert", "line_date_update")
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
           OR (OLD.status = 'ACTIVE' AND NOT ({_active_to_retired('IS NOT DISTINCT FROM')}))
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
            IF EXISTS (SELECT 1 FROM fees_feestructureline
                       WHERE structure_id = NEW.structure_id AND id <> NEW.id
                         AND LOWER(instalment_name) = LOWER(NEW.instalment_name)
                         AND due_date <> NEW.due_date)
            THEN {_raise(DATE)} END IF;
            RETURN NEW;
        END IF;
        RETURN OLD;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "CREATE TRIGGER fees_line_guard BEFORE INSERT OR UPDATE OR DELETE ON fees_feestructureline "
    "FOR EACH ROW EXECUTE FUNCTION fees_line_guard();",
    f"""
    CREATE OR REPLACE FUNCTION fees_head_guard() RETURNS trigger AS $$
    BEGIN
        IF NEW.name <> OLD.name AND {_HEAD_IN_USE} THEN {_raise(HEAD)} END IF;
        RETURN NEW;
    END;
    $$ LANGUAGE plpgsql;
    """,
    "CREATE TRIGGER fees_head_guard BEFORE UPDATE OF name ON fees_feehead "
    "FOR EACH ROW EXECUTE FUNCTION fees_head_guard();",
]
POSTGRES_REVERSE = [
    "DROP TRIGGER IF EXISTS fees_structure_guard ON fees_feestructure;",
    "DROP FUNCTION IF EXISTS fees_structure_guard();",
    "DROP TRIGGER IF EXISTS fees_line_guard ON fees_feestructureline;",
    "DROP FUNCTION IF EXISTS fees_line_guard();",
    "DROP TRIGGER IF EXISTS fees_head_guard ON fees_feehead;",
    "DROP FUNCTION IF EXISTS fees_head_guard();",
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
