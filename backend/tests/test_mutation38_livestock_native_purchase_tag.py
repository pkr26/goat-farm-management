"""The native sortable tag helper accepts its literal fifty-character cap.

ui-bug-05 re-baseline: the helper took a 12-hex CSPRNG nonce
(``B{batch}-{nonce}-{NNNN}``), the defence against a pre-claimed next batch
tag. Batch goats are now numbered ``B{batch}-{NN}`` (readable aloud and
paintable on a goat) and the shape is reserved from manual entry instead, so
the helper takes the number and its zero-padded width.
"""

import pytest

from app.services.purchases import _purchase_batch_tag


@pytest.fixture(scope="session", autouse=True)
def _database() -> None:
    """Typed integer tag inputs require no database connection."""


@pytest.fixture(autouse=True)
def _clean_tables() -> None:
    """The helper's string contract has no storage writes."""


def test_native_purchase_tag_pads_the_number_to_its_width() -> None:
    assert _purchase_batch_tag(12, 1, 2) == "B12-01"
    assert _purchase_batch_tag(12, 20, 2) == "B12-20"
    assert _purchase_batch_tag(12, 7, 3) == "B12-007"
    assert _purchase_batch_tag(12, 100, 2) == "B12-100"  # width is a minimum


@pytest.mark.parametrize(("batch_id", "length"), [(12, 49), (123, 50), (1234, 51)])
def test_native_purchase_tag_accepts_fifty_characters_and_rejects_above(
    batch_id: int, length: int
) -> None:
    # The typed helper declares no width precondition: a 45-digit width
    # reaches the column's fifty characters at a three-digit batch id.
    expected = f"B{batch_id}-{1:045d}"
    assert len(expected) == length
    if length == 51:
        with pytest.raises(ValueError, match="exceeds 50 characters"):
            _purchase_batch_tag(batch_id, 1, 45)
    else:
        try:
            tag = _purchase_batch_tag(batch_id, 1, 45)
        except ValueError as error:
            pytest.fail(f"native tag at its valid length cap must succeed: {error!r}")
        assert tag == expected
