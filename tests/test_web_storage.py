import re
from pathlib import Path

# What the browser keeps for the app is forgotten, as an account signs in or out, by the key it is
# kept under: every key with the app's prefix but those of the device's own choices. That holds
# only while every key carries the prefix and every one of the device's is known as such to the
# forgetting. web/src/browserkeeping.ts makes it so for what is kept through it: it puts the prefix
# before every name, and a name is one of those it lists, the device's among them, or the script
# does not compile. This judgment reads the interface's other scripts, no browser and no build,
# and holds that none of them names the browser's storage, so that a script written later cannot
# keep anything apart from it.
SCRIPT_FOLDER = Path(__file__).parent.parent / "web" / "src"
KEEPER = "browserkeeping.ts"
SCRIPTS = sorted(
    path
    for path in SCRIPT_FOLDER.rglob("*")
    if path.suffix in {".ts", ".tsx"} and path.name != KEEPER
)
STORAGE = re.compile(r"\b(?:localStorage|sessionStorage)\b")


def test_no_script_but_the_keeper_names_the_browsers_storage() -> None:
    naming = [
        f"{path.relative_to(SCRIPT_FOLDER)}:{number}: {line.strip()}"
        for path in SCRIPTS
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        if STORAGE.search(line)
    ]
    assert naming == []


def test_the_scripts_and_the_keeper_are_found() -> None:
    # A folder moved, or the keeper renamed, would leave the judgment above with nothing to judge.
    assert len(SCRIPTS) > 100
    assert STORAGE.search((SCRIPT_FOLDER / KEEPER).read_text())
