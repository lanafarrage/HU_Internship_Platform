"""Carry the coordinator decisions already recorded on the old documents.Placement
records over to the application's new placement fields, so nothing decided before
the switch goes back to "waiting for approval"."""
from django.db import migrations

STATUS_MAP = {
    "proposed": "Pending",
    "approved": "Approved",
    "rejected": "Rejected",
    "completed": "Completed",
}


def copy_decisions(apps, schema_editor):
    Placement = apps.get_model("documents", "Placement")
    InternshipApplication = apps.get_model("internships", "InternshipApplication")
    for placement in Placement.objects.exclude(application=None).iterator():
        InternshipApplication.objects.filter(pk=placement.application_id).update(
            placement_status=STATUS_MAP.get(placement.status, "Pending"),
            placement_note=placement.decision_note or "",
            placement_decided_at=placement.decided_at,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("documents", "0003_alter_placement_options_placement_application_and_more"),
        ("internships", "0007_internshipapplication_final_comment_and_more"),
    ]

    operations = [
        migrations.RunPython(copy_decisions, migrations.RunPython.noop),
    ]
