"""Retired CJ/VIV-based Notino GTIN backfill.

Notino product identity and offers are now acquired through the direct public
storefront connector. This historical backfill is disabled to prevent
reintroducing feed-derived prices or feed attribution into production.
"""


def main() -> None:
    raise RuntimeError(
        "Retired: Notino CJ/VIV GTIN backfill is disabled. "
        "Use the direct Notino public-storefront catalog worker."
    )


if __name__ == "__main__":
    main()
