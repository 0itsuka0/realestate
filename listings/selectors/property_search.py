import re
import unicodedata

from django.core.paginator import EmptyPage, PageNotAnInteger, Paginator
from django.http import Http404
from django.db.models import Case, IntegerField, Prefetch, Q, Value, When

from listings.models import Property, PropertyImage


_DIGIT_TRANSLATION = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
    "01234567890123456789",
)


def _normalize_digits(value):
    return str(value or "").translate(_DIGIT_TRANSLATION)


def _to_int(value):
    """Parse Persian/Arabic digits and common thousands separators safely."""
    normalized = _normalize_digits(value).replace(",", "").replace("٬", "").replace(" ", "")
    if not normalized:
        return None
    try:
        number = int(normalized)
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None



_SEARCH_TEXT_TRANSLATION = str.maketrans({
    "ي": "ی",
    "ى": "ی",
    "ك": "ک",
    "\u200c": " ",
    "\u200e": "",
    "\u200f": "",
    "ـ": "",
})
_SEARCH_STOP_WORDS = {"و", "در", "به", "از", "با", "برای", "که"}
MAX_SEARCH_QUERY_LENGTH = 120
MAX_SEARCH_TERMS = 8
SEO_FILTER_PARAMETERS = frozenset({
    "q",
    "deal_type",
    "usage_type",
    "property_type",
    "province",
    "city",
    "neighborhood",
    "bedrooms",
    "price_min",
    "price_max",
    "deposit_min",
    "deposit_max",
    "rent_min",
    "rent_max",
    "min_area",
    "max_area",
    "has_parking",
    "has_elevator",
    "has_storage",
    "has_balcony",
    "is_ground_floor",
    "is_featured",
    "sort",
})


def _normalize_search_text(value):
    """Normalize common Arabic/Persian keyboard differences and invisible marks."""
    normalized = unicodedata.normalize("NFKC", _normalize_digits(value))
    normalized = normalized.translate(_SEARCH_TEXT_TRANSLATION)
    normalized = "".join(
        char for char in normalized
        if unicodedata.category(char) != "Mn"
    )
    return " ".join(normalized.split())


def _search_terms(value):
    """Return a bounded list of distinct, punctuation-free search terms."""
    tokens = re.findall(r"[^\W_]+", _normalize_search_text(value), flags=re.UNICODE)
    return list(dict.fromkeys(
        token for token in tokens
        if token and token not in _SEARCH_STOP_WORDS
    ))[:MAX_SEARCH_TERMS]


def _search_term_variants(term):
    """Match records saved with either Persian or Arabic Yeh/Kaf characters."""
    variants = {term}
    for persian_char, arabic_char in (("ی", "ي"), ("ک", "ك")):
        for variant in tuple(variants):
            if persian_char in variant:
                variants.add(variant.replace(persian_char, arabic_char))
    return variants


def _search_term_query(term, searchable_fields):
    query = Q()
    for field_name in searchable_fields:
        for variant in _search_term_variants(term):
            query |= Q(**{f"{field_name}__icontains": variant})

    # Numeric terms can also identify an exact area, bedroom count or build year.
    if term.isdecimal() and len(term) <= 6:
        number = int(term)
        query |= Q(area=number) | Q(bedrooms=number) | Q(year_built=number)
    return query


def _apply_range(queryset, field_name, minimum, maximum):
    if minimum is not None and maximum is not None and minimum > maximum:
        minimum, maximum = maximum, minimum
    if minimum is not None:
        queryset = queryset.filter(**{f"{field_name}__gte": minimum})
    if maximum is not None:
        queryset = queryset.filter(**{f"{field_name}__lte": maximum})
    return queryset


def property_list_context(request):
    main_image_queryset = PropertyImage.objects.only(
        "id", "property_id", "image", "optimized_image", "order"
    ).order_by("order", "id")[:1]
    # Sold properties remain discoverable from the homepage. Suspended and
    # cancelled records stay private, and active listings are ordered first below.
    queryset = (
        Property.objects.filter(
            status__in=(Property.STATUS_ACTIVE, Property.STATUS_SOLD)
        )
        .defer("address", "description")
        .prefetch_related(
            Prefetch(
                "images",
                queryset=main_image_queryset,
                to_attr="_main_image_prefetch",
            )
        )
    )

    # Every distinct word must match at least one searchable field. Normalized
    # variants make Persian/Arabic keyboards and punctuation less fragile.
    search_query = request.GET.get("q", "")[:MAX_SEARCH_QUERY_LENGTH]
    searchable_fields = (
        "title", "province", "city", "neighborhood",
        "address", "description", "phone",
    )
    for term in _search_terms(search_query):
        queryset = queryset.filter(_search_term_query(term, searchable_fields))

    valid_deal_types = {value for value, _ in Property.DEAL_CHOICES}
    valid_usage_types = {value for value, _ in Property.USAGE_CHOICES}
    valid_property_types = {value for value, _ in Property.PT_CHOICES}

    deal_type = request.GET.get("deal_type", "").strip()
    if deal_type not in valid_deal_types:
        deal_type = ""
    elif deal_type:
        queryset = queryset.filter(deal_type=deal_type)

    usage_type = request.GET.get("usage_type", "").strip()
    if usage_type not in valid_usage_types:
        usage_type = ""
    elif usage_type:
        queryset = queryset.filter(usage_type=usage_type)

    property_type = request.GET.get("property_type", "").strip()
    if property_type not in valid_property_types:
        property_type = ""
    elif property_type:
        queryset = queryset.filter(property_type=property_type)

    province = request.GET.get("province", "").strip()[:100]
    city = request.GET.get("city", "").strip()[:100]
    neighborhood = request.GET.get("neighborhood", "").strip()[:100]
    if province:
        queryset = queryset.filter(province__icontains=province)
    if city:
        queryset = queryset.filter(city__icontains=city)
    if neighborhood:
        queryset = queryset.filter(neighborhood__icontains=neighborhood)

    bedrooms = _to_int(request.GET.get("bedrooms"))
    if bedrooms is not None and bedrooms <= 20:
        queryset = queryset.filter(bedrooms__gte=bedrooms)

    # Price ranges are deliberately deal-specific: sale prices are not mixed
    # with rental deposits or monthly rent.
    price_min = _to_int(request.GET.get("price_min"))
    price_max = _to_int(request.GET.get("price_max"))
    deposit_min = _to_int(request.GET.get("deposit_min"))
    deposit_max = _to_int(request.GET.get("deposit_max"))
    rent_min = _to_int(request.GET.get("rent_min"))
    rent_max = _to_int(request.GET.get("rent_max"))

    if deal_type in {Property.DEAL_SALE, Property.DEAL_PRE_SALE}:
        queryset = _apply_range(queryset, "price", price_min, price_max)
    elif deal_type == Property.DEAL_RENT:
        queryset = _apply_range(queryset, "deposit", deposit_min, deposit_max)
        queryset = _apply_range(queryset, "rent", rent_min, rent_max)

    # Retain support for old bookmarked URLs without showing area filters in
    # the redesigned public search form.
    min_area = _to_int(request.GET.get("min_area"))
    max_area = _to_int(request.GET.get("max_area"))
    if min_area is not None or max_area is not None:
        queryset = _apply_range(queryset, "area", min_area, max_area)

    for parameter, field_name in (
        ("has_parking", "has_parking"),
        ("has_elevator", "has_elevator"),
        ("has_storage", "has_storage"),
        ("has_balcony", "has_balcony"),
        ("is_ground_floor", "is_ground_floor"),
        ("is_featured", "is_featured"),
    ):
        if request.GET.get(parameter) in {"1", "true", "on"}:
            queryset = queryset.filter(**{field_name: True})

    sort = request.GET.get("sort", "newest").strip()
    active_first = Case(
        When(status=Property.STATUS_ACTIVE, then=Value(0)),
        default=Value(1),
        output_field=IntegerField(),
    )
    if sort == "oldest":
        queryset = queryset.order_by(active_first, "created_at")
    elif sort in {"price_asc", "price_desc"} and deal_type in {
        Property.DEAL_SALE, Property.DEAL_PRE_SALE, Property.DEAL_RENT
    }:
        direction = "" if sort == "price_asc" else "-"
        if deal_type == Property.DEAL_RENT:
            queryset = queryset.order_by(
                active_first, f"{direction}deposit", f"{direction}rent", "-created_at"
            )
        else:
            queryset = queryset.order_by(active_first, f"{direction}price", "-created_at")
    else:
        sort = "newest"
        queryset = queryset.order_by(active_first, "-is_featured", "-created_at")

    property_choices_grouped = [
        (
            "مسکونی",
            [
                (Property.PT_APARTMENT, "آپارتمان"),
                (Property.PT_HOUSE_VILLA, "خانه و ویلا"),
                (Property.PT_LAND_OLD, "زمین و ملک کلنگی"),
            ],
        ),
        (
            "اداری تجاری",
            [
                (Property.PT_OFFICE, "دفترکار، اتاق اداری، مطب"),
                (Property.PT_SHOP, "مغازه و غرفه"),
                (Property.PT_INDUSTRIAL, "صنعتی، کشاورزی، تجاری"),
            ],
        ),
    ]

    paginator = Paginator(queryset, 12)
    try:
        page_obj = paginator.page(request.GET.get("page") or 1)
    except (PageNotAnInteger, EmptyPage, ValueError):
        raise Http404("صفحهٔ درخواستی وجود ندارد.")

    has_filters = any(key in SEO_FILTER_PARAMETERS for key in request.GET.keys())
    if not has_filters and page_obj.number > 1:
        canonical_url = request.build_absolute_uri(f"{request.path}?page={page_obj.number}")
    else:
        canonical_url = request.build_absolute_uri(request.path)

    context = {
        "properties": page_obj.object_list,
        "page_obj": page_obj,
        "deal_choices": Property.DEAL_CHOICES,
        "usage_choices": Property.USAGE_CHOICES,
        "property_choices_grouped": property_choices_grouped,
        "filters": request.GET,
        "count": paginator.count,
        "sort": sort,
        "robots_noindex": has_filters,
        "canonical_url": canonical_url,
    }
    return context
