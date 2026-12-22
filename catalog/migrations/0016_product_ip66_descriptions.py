from django.db import migrations


# Only update the current catalog. Future products may have different ratings.
SKUS = (
    "ROCKS-EV-T1-T2-AC01",
    "ROCKS-EV-GBT-T2-AC01",
    "ROCKS-EV-T2-T2-CB01",
    "ROCKS-EV-GBT-V2L-AC01",
    "ROCKS-EV-GBT-V2L-AC05",
    "ROCKS-EV-T2-T2-CB02",
    "ROCKS-PS5-001",
    "ROCKS-PS-3AC-2A2C-20W",
    "ROCKS-PS-4AC-EU",
    "ROCKS-PS-2EU-2UK",
    "ROCKS-COMBO-5UK",
    "ROCKS-MICRO-2-2M",
    "ROCKS-MINI-USB-1UK-1EU-1A-1C-2M",
    "ROCKS-RGB-8U-2M",
    "ROCKS-3U-3SW-2M-WH",
    "ROCKS-Z12-GAN-25W",
)


def add_rating(description, rating):
    if not description.strip() or "IP66" in description.upper():
        return description
    newline = "\r\n" if "\r\n" in description else "\n"
    lines = description.split(newline)
    position = len(lines) // 2
    # Keep the rating with the technical specifications when present.
    for index, line in enumerate(lines):
        if line.strip().rstrip(":") in ("Product Features", "مميزات المنتج"):
            position = index
            while position and not lines[position - 1].strip():
                position -= 1
            break
    if position and lines[position - 1].startswith("- "):
        rating = "- " + rating
    elif position and not lines[position - 1].strip():
        rating += newline
    lines.insert(position, rating)
    return newline.join(lines)


def update_descriptions(apps, schema_editor):
    products = apps.get_model("catalog", "Product").objects.using(schema_editor.connection.alias)
    for product in products.filter(sku__in=SKUS):
        products.filter(pk=product.pk).update(
            description=add_rating(product.description, "Water & Dust Resistance: IP66"),
            description_ar=add_rating(product.description_ar, "مقاومة الماء والأتربة: IP66"),
        )


class Migration(migrations.Migration):
    dependencies = [("catalog", "0015_product_display_order")]
    operations = [migrations.RunPython(update_descriptions, migrations.RunPython.noop)]
