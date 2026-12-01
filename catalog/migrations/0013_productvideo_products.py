from django.db import migrations, models


def copy_product_links(apps, schema_editor):
    ProductVideo = apps.get_model("catalog", "ProductVideo")
    database = schema_editor.connection.alias
    links = ProductVideo.products.through.objects.using(database)
    videos = ProductVideo.objects.using(database).order_by("pk").values_list("pk", "product_id")
    batch = []
    for video_id, product_id in videos.iterator(chunk_size=1000):
        batch.append(links.model(productvideo_id=video_id, product_id=product_id))
        if len(batch) == 1000:
            links.bulk_create(batch)
            batch.clear()
    links.bulk_create(batch)


class Migration(migrations.Migration):
    dependencies = [
        ("catalog", "0012_productvideo_video_height_productvideo_video_width"),
    ]

    operations = [
        migrations.AddField(
            model_name="productvideo",
            name="products",
            field=models.ManyToManyField(related_name="+", to="catalog.product", verbose_name="المنتجات المرتبطة"),
        ),
        migrations.RunPython(copy_product_links),
        migrations.RemoveField(model_name="productvideo", name="product"),
        migrations.AlterField(
            model_name="productvideo",
            name="products",
            field=models.ManyToManyField(related_name="videos", to="catalog.product", verbose_name="المنتجات المرتبطة"),
        ),
    ]
