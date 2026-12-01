from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.forms import inlineformset_factory, modelform_factory

from catalog.models import Product, ProductVariant, ProductVideo, SpecificationTemplate, WarrantyTemplate

from .registry import FIELD_LABELS


class StaffAuthenticationForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not user.is_staff:
            raise ValidationError("هذا الحساب لا يملك صلاحية دخول لوحة الإدارة.", code="not_staff")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].label = "اسم المستخدم"
        self.fields["password"].label = "كلمة المرور"
        for field in self.fields.values():
            field.widget.attrs["class"] = "cp-input"


class DashboardModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, field in self.fields.items():
            field.label = FIELD_LABELS.get(name, field.label)
            widget = field.widget
            current = widget.attrs.get("class", "")
            widget.attrs["class"] = f"cp-input {current}".strip()
            if isinstance(widget, forms.Textarea):
                widget.attrs.setdefault("rows", 5)
            if field.required:
                widget.attrs["aria-required"] = "true"
            if name == "video":
                widget.attrs["accept"] = "video/mp4,.mp4"

    def clean(self):
        cleaned = super().clean()
        for arabic_name in (name for name in self.fields if name.endswith("_ar")):
            english_name = arabic_name[:-3]
            if english_name not in self.fields:
                continue
            english_value = cleaned.get(english_name)
            arabic_value = cleaned.get(arabic_name)
            if isinstance(english_value, str) and english_value.strip() and not str(arabic_value or "").strip():
                self.add_error(arabic_name, "أدخل النسخة العربية حتى لا يظهر النص الإنجليزي في الواجهة العربية.")
        return cleaned


class ProductControlForm(DashboardModelForm):
    class Meta:
        model = Product
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["price"].help_text = "يمكن ترك السعر فارغًا للمنتج القادم قريبًا وإضافته لاحقًا عند إتاحته للبيع."
        self.fields["is_coming_soon"].help_text = "اعرض المنتج كإطلاق جديد قريبًا، حتى لو لم تحدد له سعرًا بعد. لن يكون متاحًا للطلب حتى تلغي هذا الخيار."
        for name in ("specification_template", "warranty_template"):
            self.fields[name].help_text = "عند اختيار قالب مشترك يظهر نصه بدل النص الخاص بالمنتج. اتركه فارغًا لاستخدام النص الخاص."
        for name in ("specifications_text", "warranty_text"):
            self.fields[name].widget.attrs["dir"] = "ltr"
            self.fields[f"{name}_ar"].widget.attrs["dir"] = "rtl"

    def clean(self):
        cleaned = super().clean()
        for name in ("specifications_text", "warranty_text"):
            if cleaned.get(f"{name}_ar") and not cleaned.get(name):
                self.add_error(name, "أدخل النسخة الإنجليزية أيضًا.")
        return cleaned


class ProductVideoControlForm(DashboardModelForm):
    class Meta:
        model = ProductVideo
        exclude = ("poster",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["video"].help_text = "MP4 حتى 50 ميجابايت. يُفضّل H.264 مع Fast Start وحجم أقل من 15 ميجابايت. تظهر لقطة بداية من الفيديو بدون صورة غلاف، ويبدأ التشغيل عند الضغط."
        self.fields["video"].help_text = "MP4 حتى 50 ميجابايت. يُفضّل H.264 مع Fast Start وحجم أقل من 15 ميجابايت. تظهر لقطة بداية من الفيديو بدون صورة غلاف، ويبدأ التشغيل عند الضغط."
        self.fields["product"].label_from_instance = lambda obj: f"{obj.name_ar or obj.name} ({obj.sku})"
        self.fields["title_ar"].widget.attrs["placeholder"] = "قبل ما تطلبه… شوف إيه جوّه العلبة"
        self.fields["title"].widget.attrs["placeholder"] = "Before you order, see what's inside"
        self.fields["show_on_homepage"].help_text = "يظهر كارت بعنوان الفيديو بعد المنتجات في الرئيسية، ويفتح الفيديو مباشرة عند الضغط. يظهر الفيديو أيضًا في صفحة المنتج قبل المواصفات."


class ProductSelectionField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return f"{obj.name_ar or obj.name} — {obj.name} ({obj.sku})"


class SharedTextControlForm(DashboardModelForm):
    products = ProductSelectionField(
        queryset=Product.objects.order_by("name", "pk"),
        label="المنتجات المرتبطة", required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="اختر المنتجات التي تستخدم هذا النص. الاختيار يستبدل قالب هذا القسم فقط، وإلغاء الاختيار يعيد النص الخاص بالمنتج. تعديل النص يحدّث جميع المنتجات المرتبطة.",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["products"].widget.attrs["class"] = "cp-product-options"
        self.fields["name"].label = "اسم القالب (للإدارة)"
        self.fields["text"].widget.attrs["dir"] = "ltr"
        self.fields["text_ar"].widget.attrs["dir"] = "rtl"
        if self.instance.pk:
            self.initial["products"] = self.instance.products.values_list("pk", flat=True)

    def _save_m2m(self):
        super()._save_m2m()
        field = "specification_template" if isinstance(self.instance, SpecificationTemplate) else "warranty_template"
        selected = self.cleaned_data["products"]
        self.instance.products.exclude(pk__in=selected).update(**{field: None})
        selected.update(**{field: self.instance})


class ProductLengthForm(DashboardModelForm):
    class Meta:
        model = ProductVariant
        fields = ("label", "label_ar", "sku", "price", "stock_quantity", "is_active")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["label"].label = "الطول"
        self.fields["label"].help_text = "مثال: 2 متر أو 5 متر."
        self.fields["label_ar"].label = "الطول بالعربية"
        self.fields["label_ar"].help_text = "مثال: ٢ متر."
        self.fields["sku"].label = "رمز هذا الطول"
        self.fields["price"].label = "سعر هذا الطول"
        self.fields["price"].required = True
        self.fields["stock_quantity"].label = "مخزون هذا الطول"


def product_length_formset(*, can_delete=True):
    return inlineformset_factory(
        Product,
        ProductVariant,
        form=ProductLengthForm,
        fields=("label", "label_ar", "sku", "price", "stock_quantity", "is_active"),
        extra=1,
        can_delete=can_delete,
    )


class UserControlForm(DashboardModelForm):
    new_password = forms.CharField(
        label="كلمة مرور جديدة",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "class": "cp-input"}),
        help_text="اتركها فارغة للاحتفاظ بكلمة المرور الحالية.",
    )
    confirm_password = forms.CharField(
        label="تأكيد كلمة المرور",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "class": "cp-input"}),
    )

    class Meta:
        model = User
        fields = (
            "username", "email", "first_name", "last_name", "is_active", "is_staff", "is_superuser",
            "groups", "user_permissions",
        )
        widgets = {
            "groups": forms.CheckboxSelectMultiple,
            "user_permissions": forms.SelectMultiple(attrs={"size": 14}),
        }

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("new_password")
        if not self.instance.pk and not password:
            self.add_error("new_password", "كلمة المرور مطلوبة عند إنشاء مستخدم جديد.")
        if password != cleaned.get("confirm_password"):
            self.add_error("confirm_password", "كلمتا المرور غير متطابقتين.")
        return cleaned

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get("new_password"):
            user.set_password(self.cleaned_data["new_password"])
        if commit:
            user.save()
            self.save_m2m()
        return user


def _formfield_callback(db_field, **kwargs):
    formfield = db_field.formfield(**kwargs)
    if not formfield:
        return formfield
    formfield.label = FIELD_LABELS.get(db_field.name, formfield.label)
    if isinstance(db_field, models.JSONField):
        formfield.widget = forms.Textarea(attrs={"rows": 7, "dir": "ltr", "class": "cp-input cp-code"})
    elif isinstance(db_field, models.DateTimeField):
        formfield.widget = forms.DateTimeInput(attrs={"type": "datetime-local", "class": "cp-input"}, format="%Y-%m-%dT%H:%M")
        formfield.input_formats = ("%Y-%m-%dT%H:%M",)
    return formfield


def form_for(config):
    if config["model"] is User:
        return UserControlForm
    if config["model"] is Product:
        return ProductControlForm
    if config["model"] is ProductVideo:
        return ProductVideoControlForm
    if config["model"] in (SpecificationTemplate, WarrantyTemplate):
        return modelform_factory(config["model"], form=SharedTextControlForm, fields=("name", "text", "text_ar", "products"))
    base_form = modelform_factory(config["model"], form=DashboardModelForm, fields="__all__", formfield_callback=_formfield_callback)
    return base_form
