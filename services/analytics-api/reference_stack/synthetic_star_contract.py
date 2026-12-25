"""A DRAFT multi-table contract over the synthetic star schema (WP-D1, `reference_stack/synthetic/star.py`). SYNTHETIC DATA.

NOT CERTIFIED. Its lifecycle is `draft` and every metric is `candidate`. Certification is the owner's decision. The one certified part is
the synonym words in `SYNONYMS` (owner, 2026-12-17; "menu category" and "reorder" added 2026-12-22); they certify words, not any definition.

What the contract format (v1) cannot say yet is written under `metadata["todo_contract_v2"]` for WP-E1 to turn into real fields:
dataset kinds, the as-of history join, a two-level metric and join evidence. Until then the history join is `approved: false`, because a
reader that ignored its date range would count the moved restaurant twice.

Joins that must stay refused: the category to cuisine bridge (many-to-many), and menu item to restaurant (a second route from an order line to a
restaurant, which disagrees with the order's own for orphan orders).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from packages.platform_contracts.semantic import SemanticRegistryDocument

CONTRACT_ID = "food-delivery-star"
VERSION = "draft-1"
OWNER = {"id": "team.semantic-owners", "display_name": "Semantic owners", "owner_type": "team"}
RESTRICTED = {"customer_id", "customer_email", "courier_phone"}  # invented, but shaped like the real thing: never offered to a model

# dataset id -> (physical table, kind (for contract v2), grain key columns, description, columns as "name:type")
TABLES: dict[str, tuple[str, str, tuple[str, ...], str, str]] = {
    "orders": ("star_orders", "fact", ("order_id",), "One row per real order: the latest recorded version, no reversal rows, no test orders.",
               "order_id:string order_ts:timestamp order_date:date city:string country:string restaurant_id:string courier_id:string customer_id:string "
               "platform:string status:string payment_method:string currency:string subtotal:decimal total_amount:decimal items_count:integer "
               "order_number:integer days_since_prior_order:integer order_dow:integer order_hour:integer"),
    "order_items": ("star_order_items", "fact", ("order_id", "line_no"), "One row per line of a real order, with the order's currency and status.",
                    "order_id:string line_no:integer item_id:string quantity:integer unit_price_cents:integer line_total:decimal currency:string "
                    "order_status:string add_to_cart_order:integer reordered:boolean"),
    "payments": ("star_payments", "fact", ("payment_id",), "One row per payment event. A charge may be split into two rows; a few orders have none.",
                 "payment_id:string order_id:string event_ts:timestamp kind:string amount:decimal currency:string payment_method:string"),
    "order_events": ("order_events", "fact", ("event_id",), "One row per recorded event. A few orders recorded the same event twice in a day.",
                     "event_id:string order_id:string event_type:string event_ts:timestamp"),
    "menu_items": ("menu_items", "dimension", ("item_id",), "One row per dish on a restaurant's menu.",
                   "item_id:string restaurant_id:string category_id:integer name:string list_price_cents:integer"),
    "categories": ("categories", "dimension", ("category_id",), "Menu categories, each with its own cuisine.", "category_id:integer category:string cuisine_id:integer"),
    "cuisines": ("cuisines", "dimension", ("cuisine_id",), "Cuisines.", "cuisine_id:integer cuisine:string"),
    "category_cuisines": ("category_cuisines", "bridge", ("category_id", "cuisine_id"), "Every cuisine a category is listed under; one category has two.",
                          "category_id:integer cuisine_id:integer"),
    "restaurants": ("restaurants", "dimension", ("restaurant_id",), "Restaurants as they are today.", "restaurant_id:string restaurant_name:string cuisine:string city_id:integer"),
    "restaurants_history": ("restaurants_history", "dimension", ("restaurant_id", "valid_from"), "Where each restaurant was, from valid_from up to but not including valid_to.",
                            "restaurant_id:string city_id:integer city:string valid_from:date valid_to:date"),
    "couriers": ("couriers", "dimension", ("courier_id",), "Couriers.", "courier_id:string courier_phone:string vehicle:string city_id:integer"),
    "customers": ("customers", "dimension", ("customer_id",), "Customers.", "customer_id:string customer_email:string signup_date:date"),
    "calendar": ("calendar", "dimension", ("d",), "One row per day.", "d:date dow:integer week_start:date month:string"),
}

# id, from dataset, from column, to dataset, to column, cardinality, approved
JOINS = (
    ("items_to_orders", "order_items", "order_id", "orders", "order_id", "many_to_one", True),
    ("items_to_menu_items", "order_items", "item_id", "menu_items", "item_id", "many_to_one", True),
    ("menu_items_to_categories", "menu_items", "category_id", "categories", "category_id", "many_to_one", True),
    ("categories_to_cuisines", "categories", "cuisine_id", "cuisines", "cuisine_id", "many_to_one", True),
    ("orders_to_restaurants", "orders", "restaurant_id", "restaurants", "restaurant_id", "many_to_one", True),
    ("orders_to_couriers", "orders", "courier_id", "couriers", "courier_id", "many_to_one", True),
    ("orders_to_customers", "orders", "customer_id", "customers", "customer_id", "many_to_one", True),
    ("orders_to_calendar", "orders", "order_date", "calendar", "d", "many_to_one", True),
    ("payments_to_orders", "payments", "order_id", "orders", "order_id", "many_to_one", True),
    ("events_to_orders", "order_events", "order_id", "orders", "order_id", "many_to_one", True),
    ("orders_to_restaurant_history", "orders", "restaurant_id", "restaurants_history", "restaurant_id", "many_to_one", False),  # needs the date range: contract v2
    ("menu_items_to_restaurants", "menu_items", "restaurant_id", "restaurants", "restaurant_id", "many_to_one", False),
    ("categories_to_bridge", "categories", "category_id", "category_cuisines", "category_id", "many_to_many", False),
    ("bridge_to_cuisines", "category_cuisines", "cuisine_id", "cuisines", "cuisine_id", "many_to_one", False),
)

# id, dataset, column, type
DIMENSIONS = (
    ("order_date", "orders", "order_date", "temporal"), ("order_city", "orders", "city", "categorical"), ("country", "orders", "country", "categorical"),
    ("platform", "orders", "platform", "categorical"), ("status", "orders", "status", "categorical"), ("payment_method", "orders", "payment_method", "categorical"),
    ("order_dow", "orders", "order_dow", "numeric"), ("order_hour", "orders", "order_hour", "numeric"), ("order_number", "orders", "order_number", "numeric"),
    ("item_name", "menu_items", "name", "categorical"), ("category", "categories", "category", "categorical"), ("cuisine", "cuisines", "cuisine", "categorical"),
    ("restaurant_name", "restaurants", "restaurant_name", "categorical"), ("city_at_order_time", "restaurants_history", "city", "categorical"),
    ("reordered", "order_items", "reordered", "categorical"), ("payment_kind", "payments", "kind", "categorical"), ("event_type", "order_events", "event_type", "categorical"),
    ("week_start", "calendar", "week_start", "temporal"), ("calendar_month", "calendar", "month", "categorical"),
)

# id, dataset, field column, operator, literal
FILTERS = (
    ("order_not_cancelled", "orders", "status", "not_equals", "cancelled"), ("order_in_usd", "orders", "currency", "equals", "USD"),
    ("line_not_cancelled", "order_items", "order_status", "not_equals", "cancelled"), ("line_in_usd", "order_items", "currency", "equals", "USD"),
    ("payment_is_charge", "payments", "kind", "equals", "charge"), ("payment_in_usd", "payments", "currency", "equals", "USD"),
)

USD = {"kind": "currency", "code": "USD"}
# id, display name, dataset, aggregation, measure column, filters, unit, description
METRICS = (
    ("gross_sales", "Gross sales", "order_items", "sum", "line_total", ("line_not_cancelled", "line_in_usd"), USD,
     "Quantity times unit price over lines of US dollar orders that were not cancelled. Fees, tax, tips and discounts are not in it."),
    ("items_sold", "Items sold", "order_items", "sum", "quantity", ("line_not_cancelled",), {"kind": "count", "label": "items"},
     "Quantity over lines of orders that were not cancelled."),
    ("order_count", "Number of orders", "orders", "count", None, (), {"kind": "count", "label": "orders"}, "Real orders, cancelled ones included."),
    ("order_value", "Order value", "orders", "sum", "total_amount", ("order_not_cancelled", "order_in_usd"), USD,
     "Total amount of US dollar orders that were not cancelled, before refunds."),
    ("amount_charged", "Amount charged", "payments", "sum", "amount", ("payment_is_charge", "payment_in_usd"), USD,
     "Charge rows in US dollars. A split charge counts once in total, as two rows."),
    ("orders_with_events", "Orders with events", "order_events", "count_distinct", "order_id", (), {"kind": "count", "label": "orders"},
     "Distinct orders in the event log, so a repeated event counts once."),
)

# Words the owner certified on 2026-12-17 (program file: star_contract_synonyms): metric or dimension id -> its synonyms. They are the only
# certified part of this draft. A contract with synonyms is served only with the coverage check on (synonyms_need_coverage).
SYNONYMS: dict[str, tuple[str, ...]] = {
    "items_sold": ("items", "sold"),
    "amount_charged": ("charged",),
    "order_count": ("orders were placed",),
    "week_start": ("calendar week",),
    "category": ("menu category",),
    "reordered": ("reorder",),
}

TODO_CONTRACT_V2 = {
    "dataset_kind": {name: spec[1] for name, spec in TABLES.items()},
    "history_join": {"join_id": "orders_to_restaurant_history", "event_field_id": "orders.order_date",
                     "valid_from_field_id": "restaurants_history.valid_from", "valid_to_field_id": "restaurants_history.valid_to",
                     "valid_to_is": "exclusive", "approve_once": "the compiler applies the date range"},
    "per_entity_metric": {"id": "average_items_per_order", "entity_field_id": "order_items.order_id", "measure_field_id": "order_items.quantity",
                          "inner_aggregation": "sum", "outer_aggregation": "average"},
    "join_evidence": "to be profiled (WP-E1); known: orders_to_restaurants has orphan orders, orders_to_couriers has null keys",
}


def build() -> SemanticRegistryDocument:
    """The draft. It needs no data: the tables and columns are written out above, and a test holds them to what the generator writes."""
    fields, datasets, entities = [], [], []
    for name, (physical, _, key, description, columns) in TABLES.items():
        datasets.append({"id": name, "display_name": name.replace("_", " ").capitalize(), "source_asset_id": f"synthetic.{physical}",
                         "physical_name": physical, "description": f"SYNTHETIC DATA: {description}", "owner_ids": [OWNER["id"]]})
        for column in columns.split():
            column, kind = column.split(":")
            fields.append({"id": f"{name}.{column}", "dataset_id": name, "physical_name": column, "data_type": kind,
                           "classification": "restricted" if column in RESTRICTED else "internal"})
        entities.append({"id": f"{name}_row", "dataset_id": name, "grain": _grain(name, key), "owner_ids": [OWNER["id"]]})
    joins = [{"id": i, "from_dataset_id": a, "from_field_ids": [f"{a}.{ac}"], "to_dataset_id": b, "to_field_ids": [f"{b}.{bc}"],
              "cardinality": c, "approved": ok} for i, a, ac, b, bc, c, ok in JOINS]
    dimensions = [{"id": i, "dataset_id": d, "field_id": f"{d}.{c}", "entity_id": f"{d}_row", "dimension_type": t, "owner_ids": [OWNER["id"]],
                   **({"synonyms": list(SYNONYMS[i])} if i in SYNONYMS else {})} for i, d, c, t in DIMENSIONS]
    filters = [{"id": i, "dataset_id": d, "field_id": f"{d}.{c}", "operator": op, "value_source": "literal", "literal_value": v}
               for i, d, c, op, v in FILTERS]
    metrics = [{"id": i, "display_name": n, "dataset_id": d, "aggregation": agg, "measure_field_id": f"{d}.{m}" if m else None,
                "grain": _grain(d, TABLES[d][2]), "required_filter_ids": list(f), "certification": "candidate", "owner_ids": [OWNER["id"]], "unit": unit,
                **({"synonyms": list(SYNONYMS[i])} if i in SYNONYMS else {})} for i, n, d, agg, m, f, unit, _ in METRICS]
    policies = [{"id": f"policy_{m['id']}", "target_ids": [m["id"]], "classification": "internal", "allowed_purposes": ["analytics"],
                 "required_filter_ids": m["required_filter_ids"], "owner_ids": [OWNER["id"]]} for m in metrics]
    return SemanticRegistryDocument.model_validate({"lifecycle": "draft", "contract": {
        "id": CONTRACT_ID, "tenant_id": "tenant-a", "domain": "food_delivery", "version": VERSION, "owners": [OWNER], "datasets": datasets,
        "fields": fields, "entities": entities, "dimensions": dimensions, "metrics": metrics, "joins": joins, "filters": filters, "policies": policies,
        "metadata": {"certification": {"status": "NOT certified: an authored draft for the owner's review",
                                       "synonyms": "the words in SYNONYMS are certified by the owner (2026-12-17); nothing else is"},
                     "metric_descriptions": {i: text for i, *_, text in METRICS}, "todo_contract_v2": TODO_CONTRACT_V2}}})


def _grain(dataset: str, key: tuple[str, ...]) -> dict[str, Any]:
    kind = {"orders": "order", "order_items": "item", "payments": "transaction", "order_events": "row"}.get(dataset, "entity")
    return {"kind": kind, "key_field_ids": [f"{dataset}.{k}" for k in key]}


def sources(data_dir: Path) -> dict[str, Path]:
    """Physical table name -> the generated Parquet file."""
    return {spec[0]: Path(data_dir) / f"{spec[0]}.parquet" for spec in TABLES.values()}
