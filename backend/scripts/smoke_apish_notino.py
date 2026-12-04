"""Retired API.SH Notino smoke test.

API.SH is not an approved or production Notino source in this repository.
The active Notino connector reads the public Notino.fr storefront directly.
"""


def main() -> int:
    raise RuntimeError(
        "Retired: API.SH Notino smoke tests are disabled; no provider request is made."
    )


if __name__ == "__main__":
    raise SystemExit(main())
