import re
from pathlib import Path

import pytest
from PIL import ImageColor

# The interface's design is a set of variables in web/src/tokens.css: every colour, face and
# size of type, corner and timing is named there once. These judgments read the text of the
# other stylesheets and hold that none of them carries such a value of its own, so that a
# stylesheet written later cannot quietly bring back a colour or a size the design does not
# have. They read text only, no browser and no build, and find:
# - a colour written as a hexadecimal, by a colour function, or by any of CSS's names for one
#   (its 148 named colours and its system colours, the old ones but Background too, which is
#   also a property), in any property but those whose values name other things, as a face or a
#   keyframe does;
# - a face of type, in font-family or in the font shorthand, that is not one variable and
#   nothing else;
# - a size of type, in font-size or in the font shorthand, that is not a variable or, in
#   font-size, a part of the type around it;
# - a corner that is not a variable, or a whole or round one;
# - a timing in a transition or an animation that is not a variable;
# - a name the stylesheets used before the design's variables;
# - a variable that is used and given nowhere, so that what names it takes nothing.
STYLESHEET_FOLDER = Path(__file__).parent.parent / "web" / "src"
TOKENS = "tokens.css"
STYLESHEETS = sorted(path for path in STYLESHEET_FOLDER.glob("*.css") if path.name != TOKENS)

# Names the stylesheets used before the design's variables. tokens.css no longer defines
# them, so a rule that names one would take nothing.
OLD_NAMES = ("--paper", "--panel", "--muted")
COLOUR_FUNCTION = re.compile(
    r"\b(rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|device-cmyk|alpha|contrast-color|light-dark)\(",
    re.IGNORECASE,
)
HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}\b")
# CSS's named colours, which are those Pillow knows by name, and its system colours.
SYSTEM_COLOURS = (
    "AccentColor",
    "AccentColorText",
    "ActiveText",
    "ButtonBorder",
    "ButtonFace",
    "ButtonText",
    "Canvas",
    "CanvasText",
    "Field",
    "FieldText",
    "GrayText",
    "Highlight",
    "HighlightText",
    "LinkText",
    "Mark",
    "MarkText",
    "SelectedItem",
    "SelectedItemText",
    "VisitedText",
    # The old ones, which browsers still take.
    "ActiveBorder",
    "ActiveCaption",
    "AppWorkspace",
    "ButtonHighlight",
    "ButtonShadow",
    "CaptionText",
    "InactiveBorder",
    "InactiveCaption",
    "InactiveCaptionText",
    "InfoBackground",
    "InfoText",
    "Menu",
    "MenuText",
    "Scrollbar",
    "ThreeDDarkShadow",
    "ThreeDFace",
    "ThreeDHighlight",
    "ThreeDLightShadow",
    "ThreeDShadow",
    "Window",
    "WindowFrame",
    "WindowText",
)
NAMED_COLOUR = re.compile(
    r"(?<![-\w])(" + "|".join(sorted([*ImageColor.colormap, *SYSTEM_COLOURS])) + r")(?![-\w(])",
    re.IGNORECASE,
)
# Properties whose values name a face, a keyframe, an area of a grid or something else that
# may share a word with a colour.
NAMES_OTHER_THINGS = re.compile(
    r"^(font|font-family|content|quotes|animation|animation-name|transition-property|will-change|"
    r"counter-.*|grid|grid-.*|container|container-name|view-transition-.*|list-style|"
    r"list-style-type|page)$"
)
QUOTED_OR_ADDRESS = re.compile(r"\"[^\"]*\"|'[^']*'|url\([^)]*\)")
# A value every property takes, which takes it from elsewhere.
TAKEN = re.compile(r"^(inherit|initial|unset|revert|revert-layer)$")
SIZE = re.compile(r"^var\(--fs-[a-z0-9-]+\)$")
SIZE_OF_TYPE = re.compile(
    r"^(var\(--fs-[a-z0-9-]+\)|[0-9.]+(em|%)"
    r"|calc\(var\(--fs-[a-z0-9-]+\) [*/] [^()]+(\([^()]*\))?\))$"
)
CORNER = re.compile(
    r"^(var\(--r-[a-z0-9-]+\)|calc\(var\(--r-[a-z0-9-]+\) [-+] [0-9.]+px\)|0|50%|999px|inherit)$"
)
FACE = re.compile(r"^var\(--font-[a-z0-9-]+\)$")
# The words and the weight the font shorthand may begin with.
BEFORE_THE_SIZE = re.compile(r"^([a-z-]+|[0-9]+)$", re.IGNORECASE)
OLD_NAME = re.compile(r"var\((" + "|".join(OLD_NAMES) + r")(?![\w-])")
TIME = re.compile(r"(?<![-\w.])-?(?!0m?s\b)[0-9.]+(e[-+]?[0-9]+)?m?s\b", re.IGNORECASE)
# A declaration ends at its semicolon, or at the end of its rule where the last one has none.
DECLARATION = re.compile(r"(--[\w-]+|[a-zA-Z-]+)\s*+:([^;{}]*+)(?=[;}])")
VARIABLE = re.compile(r"var\(\s*(--[\w-]+)\s*")
IMPORTANT = re.compile(r"\s*!\s*important$", re.IGNORECASE)
COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)

# What is left as it is: a stylesheet, a property or None for all of them, and a part of the
# value, whose rest is still judged, or None for the whole. Each with its reason.
LEFT: tuple[tuple[str, str | None, str | None], ...] = (
    # A box of the glow on a PDF's page has the rounded ends of a highlighter's stroke, which
    # the clip that uncovers it repeats.
    ("pageglow.css", "border-radius", "3px"),
    # The sizes of a translated page's words are worked out from the page they stand on.
    ("pagetranslation.css", "font-size", "max(calc(var(--size) * var(--step)), 12px)"),
    ("pagetranslation.css", "font-size", "calc(var(--size) * var(--step))"),
    ("pagetranslation.css", "font-size", "var(--body)"),
    # The paper of a flow of a translated page is read off the page and named on the flow's own
    # element, by a name the stylesheets once used for the ground of the text.
    ("pagetranslation.css", None, "var(--paper, transparent)"),
    # The cursor of a reply being written blinks once a second.
    ("chat.css", "animation", "blink 1s steps(2) infinite"),
    # The root's size is what a rem is measured by.
    ("shared.css", "font-size", "16px"),
)


def without_what_is_left(stylesheet: str, prop: str, value: str) -> str:
    for name, left_prop, part in LEFT:
        if stylesheet == name and left_prop in (None, prop):
            value = "" if part is None else value.replace(part, "")
    return value.strip()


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


def faults_of_font(value: str) -> list[str]:
    """What the font shorthand holds of its own: after its words and its weight come the size,
    the leading after a slash, and the face."""
    rest = parts(value)
    while rest and BEFORE_THE_SIZE.match(rest[0]):
        rest.pop(0)
    size, *face = rest or [""]
    if "/" in value:
        face = face[1:]
    faults = [] if SIZE.match(size) else ["a size of type of its own"]
    return faults if FACE.match(" ".join(face)) else [*faults, "a face of its own"]


def findings(stylesheet: str, text: str) -> list[str]:
    """Each value the stylesheet holds that the design names as a variable, with its line."""
    text = COMMENT.sub(lambda comment: "\n" * comment.group().count("\n"), text)
    found: list[str] = []
    for declaration in DECLARATION.finditer(text):
        prop = declaration.group(1)
        prop = prop if prop.startswith("--") else prop.lower()
        value = IMPORTANT.sub("", VARIABLE.sub(r"var(\1", " ".join(declaration.group(2).split())))
        value = without_what_is_left(stylesheet, prop, value)
        if value == "" or TAKEN.match(value):
            continue
        line = text.count("\n", 0, declaration.start(1)) + 1
        faults: list[str] = [f"the old name {name}" for name in OLD_NAME.findall(value)]
        if COLOUR_FUNCTION.search(value) or HEX_COLOUR.search(value):
            faults.append("a colour of its own")
        elif not NAMES_OTHER_THINGS.match(prop) and NAMED_COLOUR.search(
            QUOTED_OR_ADDRESS.sub("", value)
        ):
            faults.append("a colour by name")
        if prop == "font-size" and not SIZE_OF_TYPE.match(value):
            faults.append("a size of type of its own")
        if prop == "font":
            faults.extend(faults_of_font(value))
        if prop == "font-family" and not FACE.match(value):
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


def test_every_name_css_gives_a_colour_is_known() -> None:
    # CSS names 148 colours; a list that lost some would let them through.
    assert len(ImageColor.colormap) == 148
    assert "rebeccapurple" in ImageColor.colormap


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
        ("color: navy;", "a colour by name"),
        ("background: WhiteSmoke;", "a colour by name"),
        ("border-color: darkgray;", "a colour by name"),
        ("color: Canvas;", "a colour by name"),
        ("column-rule: 1px solid red;", "a colour by name"),
        ("--edge: tomato;", "a colour by name"),
        ("color: RGB(0 0 0);", "a colour of its own"),
        ("color: device-cmyk(0 0 0 1);", "a colour of its own"),
        ("color: alpha(from var(--ink) / 0.5);", "a colour of its own"),
        ("color: WindowText;", "a colour by name"),
        ("COLOR: red;", "a colour by name"),
        ("color: red !important;", "a colour by name"),
        ("background: ThreeDFace;", "a colour by name"),
        ("color: var(--muted);", "the old name --muted"),
        ("color: var( --muted );", "the old name --muted"),
        ("color: var(--muted, var(--ink-2));", "the old name --muted"),
        ("background: var(--paper);", "the old name --paper"),
        ("font-size: 0.85rem;", "a size of type of its own"),
        ("font-size: 13px;", "a size of type of its own"),
        ("font: 600 var(--fs-s) / 1 Georgia, serif;", "a face of its own"),
        ("font: 600 var(--fs-s) / 1 Georgia, var(--font-mono);", "a face of its own"),
        ("font: 600 12px/var(--fs-s) var(--font-mono);", "a size of type of its own"),
        ("font: 600 var(--fs-s) / 1 Georgia var(--font-mono);", "a face of its own"),
        ("font-family: Georgia, serif;", "a face of its own"),
        ("font-family: var(--font-ui), Georgia;", "a face of its own"),
        ("border-radius: 0.4rem;", "a corner of its own"),
        ("border-radius: var(--r-ctl) 0 0 4px;", "a corner of its own"),
        ("border-top-left-radius: 6px;", "a corner of its own"),
        ("transition: color 0.2s;", "a timing of its own"),
        ("animation: rise 300ms ease both;", "a timing of its own"),
        ("transition-duration: 150ms;", "a timing of its own"),
        ("transition: color 140MS;", "a timing of its own"),
        ("animation-delay: -1s;", "a timing of its own"),
        ("transition: color 1e3ms;", "a timing of its own"),
    ],
)
def test_a_value_of_its_own_is_found(declaration: str, fault: str) -> None:
    found = findings("part.css", f".part {{\n  {declaration}\n}}\n")
    assert [finding.split(": ")[1] for finding in found] == [fault]
    assert found[0].startswith("part.css:2: ")


def test_a_size_and_a_face_of_their_own_in_the_font_shorthand_are_both_found() -> None:
    found = findings("part.css", ".part {\n  font: 600 12px/1 Georgia, serif;\n}\n")
    assert [finding.split(": ")[1] for finding in found] == [
        "a size of type of its own",
        "a face of its own",
    ]


def test_the_last_declaration_of_a_rule_is_read_without_its_semicolon() -> None:
    found = findings("part.css", ".part {\n  margin: 0;\n  color: #000\n}\n")
    assert found == ["part.css:3: a colour of its own: color: #000"]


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
        "font: italic 500 var(--fs-s)/1 var(--font-ui);",
        "font: var(--fs-s) var(--font-mono);",
        "font-family: inherit;",
        "color: var(--muted-line);",
        "font: unset;",
        "font-family: inherit !important;",
        "font-family: var( --font-ui );",
        "container: menu / inline-size;",
        "counter-set: snow;",
        "list-style-type: menu;",
        "view-transition-class: menu;",
        "font-family: var(--font-mono);",
        "border-radius: var(--r-ctl);",
        "border-radius: calc(var(--r-pop) - 4px);",
        "border-radius: var(--r-ctl) 0 0 var(--r-ctl);",
        "border-radius: 50%;",
        "border-radius: 999px;",
        "border-radius: 0;",
        "transition: color var(--t1), transform var(--t2) var(--spring);",
        "animation: var(--arrive);",
        "animation-name: snow;",
        "grid-template-areas: 'mark text';",
        'content: "red";',
        "background: url(red.png) no-repeat;",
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


def test_a_selector_is_not_read_as_a_declaration() -> None:
    text = (
        ".part:hover {\n  color: var(--ink);\n}\n"
        "@media (pointer: coarse) {\n  .part {\n    padding: 0;\n  }\n}\n"
    )
    assert findings("part.css", text) == []


def test_what_is_left_as_it_is_is_left_only_where_it_is_named() -> None:
    blink = ".writing::after {\n  animation: blink 1s steps(2) infinite;\n}\n"
    assert findings("chat.css", blink) == []
    assert findings("digest.css", blink) != []
    assert findings("chat.css", ".composer {\n  transition: color 1s;\n}\n") != []
    paper = ".flow {\n  box-shadow: 0 0 0 2px red, 0 0 0 1px var(--paper, transparent);\n}\n"
    assert [finding.split(": ")[1] for finding in findings("pagetranslation.css", paper)] == [
        "a colour by name"
    ]
    glow = ".page-glow > div {\n  border-radius: 3px;\n  transition: opacity 1s;\n}\n"
    assert [finding.split(": ")[1] for finding in findings("pageglow.css", glow)] == [
        "a timing of its own"
    ]


def test_a_declaration_that_never_ends_is_passed_over_at_once() -> None:
    assert findings("part.css", ".part {\n  color:" + " " * 20_000) == []


# A variable named where nothing gives it makes its declaration take nothing, and nothing says
# so. Given are those a stylesheet declares and those a script sets on an element; one named
# with a value to take in its place need not be given.
USED = re.compile(r"var\(\s*(--[\w-]+)\s*\)")
DECLARED = re.compile(r"(--[\w-]+)\s*:")
SET_BY_SCRIPT = re.compile(r"\"(--[a-z][\w-]*)\"")
# The script that reads variables of the root by name, rather than setting any.
READS_BY_NAME = "pagetalk.ts"


def declared_in(*stylesheets: Path) -> set[str]:
    return {
        name for path in stylesheets for name in DECLARED.findall(COMMENT.sub("", path.read_text()))
    }


def test_every_variable_used_is_given() -> None:
    sheets = [*STYLESHEETS, STYLESHEET_FOLDER / TOKENS]
    # The page agent's scripts too (src/pageagent), whose rules the kept page draws with.
    scripts = [path for pattern in ("*.ts", "*.tsx") for path in STYLESHEET_FOLDER.rglob(pattern)]
    assert any(path.parent.name == "pageagent" for path in scripts)
    given = declared_in(*sheets) | {
        name
        for path in scripts
        if path.name != READS_BY_NAME
        for name in SET_BY_SCRIPT.findall(path.read_text())
    }
    # A script may name a variable in a rule it writes, as the glow's does.
    used = {
        (path.name, name)
        for path in [*sheets, *scripts]
        for name in USED.findall(COMMENT.sub("", path.read_text()))
    }
    assert ("readerglow.ts", "--glow") in used
    assert {(source, name) for source, name in used if name not in given} == set()


def test_every_variable_a_script_reads_by_name_is_the_designs() -> None:
    read = set(SET_BY_SCRIPT.findall((STYLESHEET_FOLDER / READS_BY_NAME).read_text()))
    assert read != set()
    assert read - declared_in(STYLESHEET_FOLDER / TOKENS) == set()
