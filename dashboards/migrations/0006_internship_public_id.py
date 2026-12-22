import uuid

from django.db import migrations, models


def assign_public_ids(apps, schema_editor):
    Internship = apps.get_model("dashboards", "Internship")
    listings = Internship.objects.using(schema_editor.connection.alias)
    batch = []
    for listing in listings.filter(public_id__isnull=True).iterator(chunk_size=500):
        listing.public_id = uuid.uuid4()
        batch.append(listing)
        if len(batch) == 500:
            listings.bulk_update(batch, ["public_id"])
            batch.clear()
    if batch:
        listings.bulk_update(batch, ["public_id"])


class Migration(migrations.Migration):
    dependencies = [("dashboards", "0005_internship_removed_at")]

    operations = [
        migrations.AddField("internship", "public_id", models.UUIDField(null=True, editable=False)),
        migrations.RunPython(assign_public_ids, reverse_code=migrations.RunPython.noop),
        migrations.AlterField("internship", "public_id", models.UUIDField(
            default=uuid.uuid4, unique=True, editable=False)),
    ]
