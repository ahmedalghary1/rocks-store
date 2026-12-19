from decimal import Decimal
from uuid import uuid4

from django.conf import settings
from catalog.models import Product, ProductVariant


class Cart:
    def __init__(self, request):
        self.session = request.session
        self.data = self.session.setdefault("cart", {})
        if not isinstance(self.data, dict):
            self.data = {}
            self.session["cart"] = self.data
            self.session.modified = True
        self._items_cache = None
        self._coupon_cache = None

    @staticmethod
    def _quantity(value):
        try:
            return max(1, int(value))
        except (TypeError, ValueError):
            raise ValueError("Invalid quantity.")

    @staticmethod
    def _parse_key(key):
        parts = str(key).partition("~")[0].split(":", 1)
        try:
            return int(parts[0]), int(parts[1]) if len(parts) == 2 else None
        except (TypeError, ValueError):
            return None, None

    @staticmethod
    def make_key(product_id, variant_id=None):
        return f"{product_id}:{variant_id}" if variant_id else str(product_id)

    @staticmethod
    def stored_quantity(value):
        try:
            if isinstance(value, dict):
                value = value.get("quantity")
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def clean_car_type(product, value):
        if not product.requires_car_type:
            return ""
        name = " ".join(value.split()) if isinstance(value, str) else ""
        if not name or len(name) > 100 or not any(c.isalnum() for c in name):
            raise ValueError("Enter the car make and model (up to 100 characters).")
        return name

    def _other_quantity(self, key):
        base = key.partition("~")[0]
        return sum(self.stored_quantity(value) for k, value in self.data.items()
                   if k != key and k.partition("~")[0] == base)

    def _set_quantity(self, key, quantity, car_type):
        self.data[key] = {"quantity": quantity, "car_type": car_type} if car_type else quantity
        self._save()

    def add(self, product_id, quantity=1, variant_id=None, car_type=""):
        product = Product.objects.get(pk=product_id, is_active=True)
        if product.is_coming_soon:
            raise ValueError("This product is coming soon.")
        variant = None
        if variant_id:
            variant = ProductVariant.objects.get(pk=variant_id, product=product, is_active=True)
        elif product.variants.filter(is_active=True).exists():
            raise ValueError("Choose a length before adding this product to the cart.")
        available = variant.stock_quantity if variant else product.stock_quantity
        if available <= 0:
            raise ValueError("This product is currently unavailable.")
        if (variant.price if variant and variant.price is not None else product.price) is None:
            raise ValueError("This product is not available for purchase yet.")
        key = self.make_key(product.id, variant.id if variant else None)
        car_type = self.clean_car_type(product, car_type)
        if car_type:
            base = key
            key = next((k for k, value in self.data.items()
                        if k.startswith(base + "~") and isinstance(value, dict)
                        and value.get("car_type", "").casefold() == car_type.casefold()),
                       f"{base}~{uuid4().hex}")
        available -= self._other_quantity(key)
        current = self.stored_quantity(self.data.get(key, 0))
        if available <= 0 or (available <= current and car_type):
            raise ValueError("All available units are already in your cart.")
        self._set_quantity(key, min(available, current + self._quantity(quantity)), car_type)

    def update(self, item_key, quantity):
        product_id, variant_id = self._parse_key(item_key)
        if not product_id or item_key not in self.data:
            raise ValueError("Invalid cart item.")
        try:
            quantity = int(quantity)
        except (TypeError, ValueError):
            raise ValueError("Invalid quantity.")
        if quantity <= 0:
            self.remove(item_key)
            return
        product = Product.objects.get(pk=product_id, is_active=True)
        if product.is_coming_soon:
            self.remove(item_key)
            raise ValueError("This product is coming soon.")
        variant = ProductVariant.objects.get(pk=variant_id, product=product, is_active=True) if variant_id else None
        available = variant.stock_quantity if variant else product.stock_quantity
        if available <= 0:
            self.remove(item_key)
            raise ValueError("The available stock for this product has sold out.")
        available -= self._other_quantity(item_key)
        if available <= 0:
            raise ValueError("All available units are already in your cart.")
        value = self.data[item_key]
        car_type = value.get("car_type", "") if isinstance(value, dict) else ""
        self._set_quantity(item_key, min(available, quantity), car_type)

    def remove(self, item_key):
        self.data.pop(str(item_key), None)
        self._save()

    def clear(self):
        self.session["cart"] = {}
        self.session.pop("coupon_code", None)
        self.data = self.session["cart"]
        self._invalidate()
        self.session.modified = True

    def items(self):
        if self._items_cache is not None:
            return self._items_cache
        parsed = [(str(key), *self._parse_key(key)) for key in list(self.data)]
        product_ids = {product_id for _, product_id, variant_id in parsed if product_id and not variant_id}
        variant_ids = {variant_id for _, _, variant_id in parsed if variant_id}
        products = {p.id: p for p in Product.objects.filter(id__in=product_ids, is_active=True).select_related("category")}
        variants = {v.id: v for v in ProductVariant.objects.filter(
            id__in=variant_ids, is_active=True, product__is_active=True
        ).select_related("product__category")}

        result, stale = [], []
        for key, product_id, variant_id in parsed:
            variant = variants.get(variant_id) if variant_id else None
            product = variant.product if variant else products.get(product_id)
            if not product or product.is_coming_soon or (variant and variant.product_id != product_id):
                stale.append(key)
                continue
            available = variant.stock_quantity if variant else product.stock_quantity
            quantity = min(self.stored_quantity(self.data.get(key, 0)), available)
            if quantity <= 0:
                stale.append(key)
                continue
            price = variant.price if variant and variant.price is not None else product.price
            if price is None:
                stale.append(key)
                continue
            value = self.data[key]
            car_type = value.get("car_type", "") if isinstance(value, dict) else ""
            result.append({
                "car_type": car_type,
                "key": key, "product": product, "variant": variant,
                "sku": variant.sku if variant else product.sku,
                "price": price, "quantity": quantity, "stock_quantity": available,
                "total": price * quantity,
            })
        if stale:
            for key in stale:
                self.data.pop(key, None)
            self.session["cart"] = self.data
            self.session.modified = True
        self._items_cache = result
        return result

    @property
    def count(self):
        return sum(item["quantity"] for item in self.items())

    @property
    def subtotal(self):
        return sum((item["total"] for item in self.items()), Decimal("0"))

    @property
    def shipping(self):
        if not self.items() or self.subtotal >= Decimal(settings.FREE_SHIPPING_THRESHOLD):
            return Decimal("0")
        return Decimal(settings.CART_SHIPPING_COST)

    @property
    def coupon(self):
        if self._coupon_cache is not None:
            return self._coupon_cache or None
        from orders.models import Coupon
        code = self.session.get("coupon_code")
        self._coupon_cache = Coupon.objects.filter(code__iexact=code).first() if code else False
        return self._coupon_cache or None

    @property
    def discount(self):
        return self.coupon.discount_for(self.subtotal) if self.coupon else Decimal("0")

    @property
    def total(self):
        return max(Decimal("0"), self.subtotal + self.shipping - self.discount)

    def apply_coupon(self, code):
        from orders.models import Coupon
        coupon = Coupon.objects.filter(code__iexact=str(code).strip()).first()
        if not coupon or coupon.discount_for(self.subtotal) <= 0:
            return False
        self.session["coupon_code"] = coupon.code
        self._coupon_cache = coupon
        self.session.modified = True
        return True

    def remove_coupon(self):
        self.session.pop("coupon_code", None)
        self._coupon_cache = None
        self.session.modified = True

    def _invalidate(self):
        self._items_cache = None
        self._coupon_cache = None

    def _save(self):
        self._invalidate()
        self.session["cart"] = self.data
        self.session.modified = True
