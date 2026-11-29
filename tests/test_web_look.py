import re
from pathlib import Path

import pytest

# The interface's design is a set of variables in web/src/tokens.css: every colour, face and
# size of type, corner and timing is named there once. These judgments read the text of the
# other stylesheets and hold that none of them carries such a value of its own, so that a
# stylesheet written later cannot quietly bring back a colour or a size the design does not
# have. They read text only: no browser, no build.
STYLESHEET_FOLDER = Path(__file__).parent.parent / "web" / "src"
TOKENS = "tokens.css"
STYLESHEETS = sorted(path for path in STYLESHEET_FOLDER.glob("*.css") if path.name != TOKENS)

# Names the stylesheets used before the design's variables. tokens.css no longer defines
# them, so a rule that names one would take nothing.
OLD_NAMES = ("--paper", "--panel", "--muted")
COLOUR_FUNCTION = re.compile(r"\b(rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|light-dark)\(")
HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b")
NAMED_COLOUR = re.compile(
    r"(?<![-\w])(white|black|gray|grey|red|green|blue|yellow|orange|silver)(?![-\w(])"
)
TAKES_A_COLOUR = re.compile(
    r"(^|-)(color|background|border|outline|shadow|fill|stroke|decoration|caret)"
)
SIZE_OF_TYPE = re.compile(
    r"^(var\(--fs-[a-z0-9-]+\)|inherit|[0-9.]+(em|%)"
    r"|calc\(var\(--fs-[a-z0-9-]+\) [*/] [^()]+(\([^()]*\))?\))$"
)
CORNER = re.compile(
    r"^(var\(--r-[a-z0-9-]+\)|calc\(var\(--r-[a-z0-9-]+\) [-+] [0-9.]+px\)|0|50%|999px|inherit)$"
)
TIME = re.compile(r"(?<![-\w.])(?!0m?s\b)[0-9.]+m?s\b")
DECLARATION = re.compile(r"([a-z-]+)\s*:\s*([^;{}]+);")
COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)

# What is left as it is: a stylesheet, a property or None for all of them, and a part of the
# value or None for any. Each with its reason.
LEFT: tuple[tuple[str, str | None, str | None], ...] = (
    # The glow of a passage pointed at keeps timings of its own, tuned by eye.
    ("glowing.css", None, None),
    ("pageglow.css", None, None),
    # The sizes of a translated page's words are worked out from the page they stand on.
    ("pagetranslation.css", "font-size", "var(--body)"),
    ("pagetranslation.css", "font-size", "var(--size)"),
    # The cursor of a reply being written blinks once a second.
    ("chat.css", "animation", "blink 1s steps(2) infinite"),
    # The root's size is what a rem is measured by.
    ("shared.css", "font-size", "16px"),
)


def left(stylesheet: str, prop: str, value: str) -> bool:
    return any(
        stylesheet == name
        and (left_prop is None or left_prop == prop)
        and (part is None or part in value)
        for name, left_prop, part in LEFT
    )


def parts(value: str) -> list[str]:
    """The values of a list separated by spaces or slashes, what stands in brackets whole."""
    found: list[str] = []
    depth = 0
    start = 0
    for at, letter in enumerate(value):
        if letter == "(":
            depth += 1
        elif letter == ")":
            depth -= 1
        elif letter in " /" and depth == 0:
            if at > start:
                found.append(value[start:at])
            start = at + 1
    if start < len(value):
        found.append(value[start:])
    return found


def findings(stylesheet: str, text: str) -> list[str]:
    """Each value the stylesheet holds that the design names as a variable, with its line."""
    text = COMMENT.sub(lambda comment: "\n" * comment.group().count("\n"), text)
    found: list[str] = []
    for declaration in DECLARATION.finditer(text):
        prop = declaration.group(1)
        value = " ".join(declaration.group(2).split())
        if left(stylesheet, prop, value):
            continue
        line = text.count("\n", 0, declaration.start(1)) + 1
        faults: list[str] = [
            f"the old name {name}" for name in OLD_NAMES if f"var({name})" in value
        ]
        if COLOUR_FUNCTION.search(value) or HEX_COLOUR.search(value):
            faults.append("a colour of its own")
        elif TAKES_A_COLOUR.search(prop) and NAMED_COLOUR.search(value):
            faults.append("a colour by name")
        if prop == "font-size" and not SIZE_OF_TYPE.match(value):
            faults.append("a size of type of its own")
        if prop == "font" and value != "inherit" and "var(--fs-" not in value:
            faults.append("a size of type of its own")
        if prop == "font-family" and value != "inherit" and not value.startswith("var(--font-"):
            faults.append("a face of its own")
        if prop.endswith("-radius") and not all(CORNER.match(part) for part in parts(value)):
            faults.append("a corner of its own")
        if prop.startswith(("transition", "animation")) and TIME.search(value):
            faults.append("a timing of its own")
        found.extend(f"{stylesheet}:{line}: {fault}: {prop}: {value}" for fault in faults)
    return found


@pytest.mark.parametrize("stylesheet", STYLESHEETS, ids=lambda path: path.name)
def test_a_stylesheet_holds_no_colour_size_corner_or_timing_of_its_own(stylesheet: Path) -> None:
    assert findings(stylesheet.name, stylesheet.read_text()) == []


def test_the_stylesheets_are_found() -> None:
    # A folder moved or renamed would leave the judgment above with nothing to judge.
    assert len(STYLESHEETS) > 30
    assert (STYLESHEET_FOLDER / TOKENS).exists()


@pytest.mark.parametrize(
    ("declaration", "fault"),
    [
        ("color: #1a1d1d;", "a colour of its own"),
        ("background: rgb(0 0 0 / 0.2);", "a colour of its own"),
        ("box-shadow: 0 2px 8px rgba(0, 0, 0, 0.2);", "a colour of its own"),
        ("border-color: light-dark(#fff, #000);", "a colour of its own"),
        ("background: color-mix(in srgb, var(--ink) 10%, #ffffff);", "a colour of its own"),
        ("color: white;", "a colour by name"),
        ("border: 1px solid black;", "a colour by name"),
        ("color: var(--muted);", "the old name --muted"),
        ("background: var(--paper);", "the old name --paper"),
        ("font-size: 0.85rem;", "a size of type of its own"),
        ("font-size: 13px;", "a size of type of its own"),
        ("font: 600 12px/1 var(--font-mono);", "a size of type of its own"),
        ("font-family: Georgia, serif;", "a face of its own"),
        ("border-radius: 0.4rem;", "a corner of its own"),
        ("border-radius: var(--r-ctl) 0 0 4px;", "a corner of its own"),
        ("border-top-left-radius: 6px;", "a corner of its own"),
        ("transition: color 0.2s;", "a timing of its own"),
        ("animation: rise 300ms ease both;", "a timing of its own"),
        ("transition-duration: 150ms;", "a timing of its own"),
    ],
)
def test_a_value_of_its_own_is_found(declaration: str, fault: str) -> None:
    found = findings("part.css", f".part {{\n  {declaration}\n}}\n")
    assert [finding.split(": ")[1] for finding in found] == [fault]
    assert found[0].startswith("part.css:2: ")


@pytest.mark.parametrize(
    "declaration",
    [
        "color: var(--ink-2);",
        "color: currentColor;",
        "background: transparent;",
        "background: color-mix(in srgb, var(--failure) 10%, transparent);",
        "box-shadow: 0 0 0 3px var(--accent-tint);",
        "box-shadow: var(--shadow-pop);",
        "border: 1px solid var(--line);",
        "font-size: var(--fs-s);",
        "font-size: 0.86em;",
        "font-size: calc(var(--fs-read) * 1.1);",
        "font: 600 var(--fs-xs) / 1.4 var(--font-mono);",
        "font: inherit;",
        "font-family: var(--font-mono);",
        "border-radius: var(--r-ctl);",
        "border-radius: calc(var(--r-pop) - 4px);",
        "border-radius: var(--r-ctl) 0 0 var(--r-ctl);",
        "border-radius: 50%;",
        "border-radius: 999px;",
        "border-radius: 0;",
        "transition: color var(--t1), transform var(--t2) var(--spring);",
        "animation: var(--arrive);",
        "transition-delay: 0s;",
        "grid-template-columns: repeat(3, 1fr);",
        "white-space: nowrap;",
        "flex: 1 1 0;",
    ],
)
def test_a_variable_or_a_plain_value_is_let_be(declaration: str) -> None:
    assert findings("part.css", f".part {{\n  {declaration}\n}}\n") == []


def test_a_value_in_a_comment_is_let_be_and_lines_are_counted_past_it() -> None:
    text = "/* was #fff,\n   0.85rem */\n.part {\n  color: #000;\n}\n"
    assert findings("part.css", text) == ["part.css:4: a colour of its own: color: #000"]


def test_what_is_left_as_it_is_is_left_only_where_it_is_named() -> None:
    blink = ".writing::after {\n  animation: blink 1s steps(2) infinite;\n}\n"
    assert findings("chat.css", blink) == []
    assert findings("digest.css", blink) != []
    assert findings("chat.css", ".composer {\n  transition: color 1s;\n}\n") != []
