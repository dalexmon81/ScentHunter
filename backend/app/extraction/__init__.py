"""Known-product extraction boundary for retailer connector records."""
from .product import (
    ConnectorProvenance,
    ExtractedProductRecord,
    extract_price_stock_observation,
    extract_product_record,
)

__all__ = [
    "ConnectorProvenance", "ExtractedProductRecord", "extract_product_record",
    "extract_price_stock_observation",
]
