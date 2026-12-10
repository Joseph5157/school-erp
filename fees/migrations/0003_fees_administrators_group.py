# ADR 0030 (F11): fee access is its own group. School Administrators get nothing here; a person
# manages fees only when added to this group.

from django.contrib.auth.management import create_permissions
from django.db import migrations

GROUP = "Fees Administrators"
CODENAMES = [
    "view_feehead", "add_feehead", "change_feehead",
    "view_feestructure", "add_feestructure", "change_feestructure",
    "view_feestructureline", "add_feestructureline", "delete_feestructureline",
]


def create_group(apps, schema_editor):
    alias = schema_editor.connection.alias
    config = apps.get_app_config("fees")
    config.models_module = True
    create_permissions(config, verbosity=0, using=alias, apps=apps)
    config.models_module = None
    Group = apps.get_model("auth", "Group")
    Permission = apps.get_model("auth", "Permission")
    wanted = Permission.objects.using(alias).filter(
        content_type__app_label="fees", codename__in=CODENAMES
    )
    group = Group.objects.using(alias).filter(name=GROUP).first()
    if group is None:
        group = Group.objects.using(alias).create(name=GROUP)
    elif group.permissions.exclude(pk__in=wanted).exists():
        raise RuntimeError(
            f'A group named "{GROUP}" already exists with other permissions. Rename it, then run '
            "the migration again."
        )
    group.permissions.add(*wanted)


def remove_group(apps, schema_editor):
    alias = schema_editor.connection.alias
    Group = apps.get_model("auth", "Group")
    group = Group.objects.using(alias).filter(name=GROUP).first()
    # Delete the group only while nobody is in it.
    if group is not None and not group.user_set.exists():
        group.delete()


class Migration(migrations.Migration):
    dependencies = [
        ("fees", "0002_structure_guards"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [migrations.RunPython(create_group, remove_group)]
