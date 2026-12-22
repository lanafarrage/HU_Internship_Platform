from django.db import migrations


def activate_pending_signups(apps, schema_editor):
    User = apps.get_model("accounts", "User")
    User.objects.using(schema_editor.connection.alias).filter(
        is_active=False, email_verification_pending=True, role__in=("student", "company_rep"),
    ).update(is_active=True)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_user_email_verification_pending")]

    operations = [
        migrations.RunPython(activate_pending_signups, reverse_code=migrations.RunPython.noop),
        migrations.RemoveField(model_name="user", name="email_verification_pending"),
    ]
