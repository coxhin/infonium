from typing import Any

# What the service answered before reading marks and the trash, read from what it answers now:
# an item of a library kept before has no mark and is not in the trash, and a note of one has no
# citation of an item deleted for good.
MARK = "mark"
TRASH = "trash"
DELETED = "deleted"
ADMISSION = "admission"
ITEM = "item"


def entry_before_marks(entry: dict[str, Any]) -> dict[str, Any]:
    assert entry[MARK] is None, f"an item of a library kept before marks is marked: {entry}"
    assert entry[TRASH] is None, f"an item of a library kept before the trash is in it: {entry}"
    return {field: value for field, value in entry.items() if field not in (MARK, TRASH)}


def posting_before_marks(posting: dict[str, Any]) -> dict[str, Any]:
    admission = posting[ADMISSION]
    if ITEM not in admission:
        return posting
    return {**posting, ADMISSION: {**admission, ITEM: entry_before_marks(admission[ITEM])}}


def note_before_deletions(view: dict[str, Any]) -> dict[str, Any]:
    assert view[DELETED] == [], (
        f"a note of a library kept before items were deleted cites a deleted item: {view}"
    )
    return {field: value for field, value in view.items() if field != DELETED}
