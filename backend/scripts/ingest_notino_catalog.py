"""Retired legacy Notino CJ/VIV utility.

Notino's active Catalog-First ingestion now uses the direct public-storefront
connector. This historical command is disabled to prevent feed-based
discovery, offer promotion, or accidental production database writes.
"""


def main() -> int:
    raise RuntimeError(
        "Retired: Notino CJ/VIV utilities are disabled. "
        "Use the direct Notino public-storefront catalog worker."
    )


if __name__ == "__main__":
    raise SystemExit(main())
