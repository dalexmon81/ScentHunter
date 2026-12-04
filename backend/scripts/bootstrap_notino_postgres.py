"""Retired legacy Notino CJ/VIV bootstrap.

Production Notino discovery, fetch and refresh now run through the direct
public-storefront connector and the catalog-first background worker.
This historical bootstrap is intentionally disabled so it cannot reintroduce
CJ/VIV ingestion or write to the production catalog.
"""


def main() -> None:
    raise RuntimeError(
        "Retired: Notino CJ/VIV bootstrap is disabled. "
        "Use the direct Notino public-storefront catalog worker."
    )


if __name__ == "__main__":
    main()
