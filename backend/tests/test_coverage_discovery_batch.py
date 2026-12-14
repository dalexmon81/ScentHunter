"""Pure-logic tests for coverage_discovery_batch target selection."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "coverage_discovery_batch.py"
spec = importlib.util.spec_from_file_location("coverage_discovery_batch", SCRIPT)
batch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(batch)


def row(brand, fragrance, sabina=0, pz=0, easy=0, size=50, conc="edp"):
    return {
        "product_variant_id": f"{brand}-{fragrance}-{size}",
        "brand": brand,
        "fragrance": fragrance,
        "concentration": conc,
        "size_ml": size,
        "publishable_by_store": {
            "sabina-es": sabina,
            "parfumzentrum-de": pz,
            "easycosmetic-de": easy,
        },
    }


def test_hole_cells_only_for_partially_covered_variants():
    rows = [
        row("Azzaro", "Most Wanted", sabina=1, pz=1, easy=1),  # full
        row("Azzaro", "Most Wanted", sabina=1, size=100),  # 2 holes
        row("Dior", "Sauvage"),  # zero everywhere: not a hole
    ]
    cells = batch.hole_cells(rows)
    assert [(c["store_slug"], c["size_ml"]) for c in cells] == [
        ("parfumzentrum-de", 100),
        ("easycosmetic-de", 100),
    ]


def test_zero_targets_prioritise_fragrances_with_covered_variant():
    rows = [
        row("Azzaro", "Most Wanted", sabina=1, size=50),
        row("Azzaro", "Most Wanted", size=150),
        row("Creed", "Aventus", size=50),
        row("Creed", "Aventus", size=100),
        row("Creed", "Aventus", size=30),
    ]
    targets = batch.zero_fragrance_targets(rows, max_fragrances=5)
    assert [t["query"] for t in targets] == ["Azzaro Most Wanted", "Creed Aventus"]
    assert targets[0]["has_covered_variant"] is True
    assert len(targets[1]["zero_variants"]) == 3


def test_zero_targets_respect_cap():
    rows = [row("A", "One"), row("B", "Two"), row("C", "Three")]
    assert len(batch.zero_fragrance_targets(rows, max_fragrances=2)) == 2


def test_hole_targets_group_cells_per_store_and_fragrance():
    rows = [
        row("Azzaro", "Most Wanted", sabina=1, size=50),
        row("Azzaro", "Most Wanted", sabina=1, size=100),
    ]
    targets = batch.hole_fragrance_targets(rows)
    assert [(t["store_slug"], len(t["cells"])) for t in targets] == [
        ("easycosmetic-de", 2),
        ("parfumzentrum-de", 2),
    ]
    assert all(t["query"] == "Azzaro Most Wanted" for t in targets)



def test_run_batch_expired_deadline_defers_without_db():
    import time as _time

    def no_db():
        raise AssertionError("expired chunk must not touch the DB")

    outcomes = batch.run_batch(
        no_db,
        targets=[{"store_slug": "sabina-es", "query": "x", "label": "hole x"}],
        apply=True,
        max_candidates=1,
        max_fetches=1,
        sleep_seconds=0,
        deadline=_time.monotonic() - 1,
    )
    assert outcomes["deferred_time_limit"] == 1


def test_rotate_advances_past_stuck_targets():
    targets = ["a", "b", "c", "d", "e", "f"]
    assert batch.rotate(targets, 0) == targets
    assert batch.rotate(targets, 5)[:2] == ["f", "a"]
    assert batch.rotate(targets, 12) == targets
    assert batch.rotate([], 3) == []


def test_discovery_offset_rotates_zero_targets():
    rows = [row(f"Brand{i}", f"Frag{i}") for i in range(8)]
    first = [t["fragrance"] for t in
             batch.rotate(batch.zero_fragrance_targets(rows, 10**9), 0)[:5]]
    second = [t["fragrance"] for t in
              batch.rotate(batch.zero_fragrance_targets(rows, 10**9), 5)[:5]]
    assert first == ["Frag0", "Frag1", "Frag2", "Frag3", "Frag4"]
    assert second == ["Frag5", "Frag6", "Frag7", "Frag0", "Frag1"]
    assert first != second
