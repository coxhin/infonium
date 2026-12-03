from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from infonium.words import Words


class DigestStyle(StrEnum):
    # The styles a digest is written in, in the order a reader is offered them: those written
    # by a recipe, then the reader's own.
    OVERVIEW = "overview"
    GUIDE = "guide"
    FLASH = "flash"
    BRIEF = "brief"
    PAPER = "paper"
    OUTLINE = "outline"
    FAQ = "faq"
    CUSTOM = "custom"


RecipeStyle = Literal[
    DigestStyle.OVERVIEW,
    DigestStyle.GUIDE,
    DigestStyle.FLASH,
    DigestStyle.BRIEF,
    DigestStyle.PAPER,
    DigestStyle.OUTLINE,
    DigestStyle.FAQ,
]


class Recipe(BaseModel):
    # A style of digest as data, the shape a recipe plugin takes: its name and the description
    # of what its digest holds, as a reader is offered them in each interface language, and its
    # section rules, the part of a digest's instructions that says which sections to write and
    # what each holds.
    name: Words
    description: Words
    section_rules: str


# The style written by the reader's own instructions, in place of a recipe's section rules.
CUSTOM_NAME = Words(zh="自定义", en="Custom")
CUSTOM_DESCRIPTION = Words(
    zh="写下你想要的结构、篇幅和语气。引用、语言和标点的规则照旧。",
    en=(
        "Describe the structure, length and tone you want. The rules for citations, language "
        "and punctuation still hold."
    ),
)

# The recipes, each under the style it writes.
RECIPES: dict[RecipeStyle, Recipe] = {
    DigestStyle.OVERVIEW: Recipe(
        name=Words(zh="概述与要点", en="Overview and takeaways"),
        description=Words(
            zh=(
                "3\N{EN DASH}5 句概述\N{FULLWIDTH COMMA}加 5\N{EN DASH}10 条值得记住的要点。"
                "原来的写法\N{FULLWIDTH COMMA}适合大多数文章。"
            ),
            en=(
                "An overview in 3\N{EN DASH}5 sentences, then 5\N{EN DASH}10 takeaways worth "
                "remembering. The original style, suited to most articles."
            ),
        ),
        section_rules="""\
Write two sections.

The first section is titled with the word for "Summary" in the output language, and is a \
list. It holds three to five statements, one sentence each, that together tell what the \
document is about, what it argues or reports, and what it concludes.

The second section is titled with the word for "Takeaways" in the output language, and is a \
list. It holds five to ten statements that a careful reader would want to keep: the key \
claims, findings, numbers, definitions, recommendations and caveats. Each statement stands \
on its own and is specific.
""",
    ),
    DigestStyle.GUIDE: Recipe(
        name=Words(zh="导读", en="Guide"),
        description=Words(
            zh=(
                "一段概要\N{FULLWIDTH LEFT PARENTHESIS}关键词加粗\N{FULLWIDTH RIGHT PARENTHESIS}"
                "\N{FULLWIDTH COMMA}加 3\N{EN DASH}6 个关键主题。仿 Gemini Notebook 的来源导读。"
            ),
            en=(
                "A paragraph of overview, its key words in bold, then 3\N{EN DASH}6 key topics. "
                "Modelled on the source guide of Gemini Notebook."
            ),
        ),
        section_rules="""\
Write two sections.

The first section is titled with the word for "Overview" in the output language, and is a \
paragraph. It holds three to six statements, one sentence each: what the source is, its \
kind and, where it names them, its author or speakers; its main argument or findings; and \
where it ends up.

The second section is titled with the words for "Key topics" in the output language, and is \
a list. It holds three to six statements, one for each topic the document takes up, in the \
order it takes them up. Each statement begins with the topic's name in bold and a colon, \
then says what the document says about that topic in one or two sentences.
""",
    ),
    # Its one section has a title, though the style's name stands in the row of styles above
    # it, and the rules say that the title follows the statements. gpt-6.1-terra and gpt-6-luna
    # write a section's title after its statements, and there at times never ended their reply
    # but wrote white space: of two short sources, in 15 of 55 flashes whose rules did not say
    # where the title goes, empty or this one, and in none of 54 whose rules said so.
    DigestStyle.FLASH: Recipe(
        name=Words(zh="快讯", en="Flash"),
        description=Words(
            zh=(
                "1\N{EN DASH}3 句\N{FULLWIDTH COMMA}最要紧的事先说\N{FULLWIDTH COMMA}"
                "再补一两处关键的数字或后果。仿新闻快讯的倒金字塔导语。适合扫一眼"
                "\N{FULLWIDTH COMMA}决定读不读。"
            ),
            en=(
                "1\N{EN DASH}3 sentences, the most important thing first, then a key number or "
                "consequence or two. Modelled on the inverted-pyramid lead of a news flash. For a "
                "glance that decides whether to read on."
            ),
        ),
        section_rules="""\
Write one section. It is titled with the words for "News flash" in the output language (in \
Chinese 快讯), and is a paragraph. After the statements, write the title, and only then end \
the section. It holds one to three statements, one sentence each, written as a news flash \
is: the most important thing first, in short sentences without asides, each of at most \
about 60 characters in Chinese, or as short in another language.

The first statement is the lead: the newest or most consequential thing the document \
reports, with who did what, and when and where, as far as the document says. Of a document \
that reports no event, such as a paper, an essay or a guide, it is the document's main \
finding, claim or advice, not the method or the steps that lead to it. Call a person or an \
organisation by the name the document gives them, not "the author" or "the agencies", \
wherever the document gives one. Where it gives none, call them as the document does, such as \
"the author" (in Chinese 作者), and never by a name from outside the document.

Each further statement adds the detail that matters most after the lead, such as a key \
number, a consequence or what comes next. Leave out background, history and anything the \
lead already says.
""",
    ),
    DigestStyle.BRIEF: Recipe(
        name=Words(zh="简报", en="Brief"),
        description=Words(
            zh=(
                "一句话结论、为什么重要、关键事实、保留与接下来。"
                "仿 Axios 的 Smart Brevity 和“结论先行”\N{FULLWIDTH LEFT PARENTHESIS}BLUF"
                "\N{FULLWIDTH RIGHT PARENTHESIS}。适合新闻、公告、报告。"
            ),
            en=(
                "The bottom line in one sentence, why it matters, key facts, caveats and what "
                "comes next. Modelled on Axios's Smart Brevity and BLUF (bottom line up front). "
                "For news, announcements and reports."
            ),
        ),
        section_rules="""\
Write these sections, in this order.

The first section is titled with the words for "Bottom line" in the output language, in its \
sense of the conclusion that counts (in Chinese 核心结论, never 底线), and is a paragraph. It \
holds one statement: what is new, or what the document concludes, in one sentence a reader \
could stop after.

The second section is titled with the words for "Why it matters" in the output language, \
and is a paragraph. It holds one or two statements: why it matters as the document presents \
it, meaning its stakes, its impact, or the larger trend it belongs to. Leave it out when the \
document does not say.

The third section is titled with the words for "Key facts" in the output language, and is a \
list. It holds three to six statements: the facts, numbers and details that support the \
bottom line.

The fourth section is titled with the words for "Yes, but" in the output language, as a \
heading of reservations (in Chinese 保留意见, never a bare 但是), and is a list. It holds up to \
three statements: caveats, counterpoints or uncertainties that the document states. Leave it \
out when the document states none.

The fifth section is titled with the words for "What's next" in the output language, and is \
a list. It holds up to three statements: what the document says comes next, such as dates, \
decisions and open questions. Leave it out when the document says nothing of it.
""",
    ),
    DigestStyle.PAPER: Recipe(
        name=Words(zh="论文精读", en="Paper close reading"),
        description=Words(
            zh=(
                "一句话、问题与动机、方法、结果、局限。"
                "参考 Keshav 的三遍读论文法和 Fabric 的 summarize_paper。适合论文和技术报告。"
            ),
            en=(
                "The work in one sentence, its problem and motivation, method, results and "
                "limitations. Based on Keshav's three-pass way of reading a paper and Fabric's "
                "summarize_paper. For papers and technical reports."
            ),
        ),
        section_rules="""\
Write these sections, in this order.

The first section is titled with the words for "In one sentence" in the output language, and \
is a paragraph. It holds one statement: the problem the work addresses, and its main \
contribution or result.

The second section is titled with the words for "Problem and motivation" in the output \
language, and is a list. It holds one to three statements: the question, why it matters, and \
the gap in earlier work that the document names. State the gap itself, not that the document \
names it.

The third section is titled with the word for "Method" in the output language, and is a \
list. It holds two to five statements: how the work goes about it, such as its key idea, its \
models, its data and its setup, and what the document says is new about it.

The fourth section is titled with the word for "Results" in the output language, and is a \
list. It holds two to six statements: the main findings, with the numbers, datasets, \
baselines and measures as the document reports them.

The fifth section is titled with the word for "Limitations" in the output language, and is a \
list. It holds up to four statements: the limitations, assumptions and open questions that \
the document itself states. Judge nothing of the work's quality yourself. Leave it out when \
the document states none.

When the document is not a paper, write the sections that apply to it and leave out the \
rest.
""",
    ),
    DigestStyle.OUTLINE: Recipe(
        name=Words(zh="章节速览", en="Sections at a glance"),
        description=Words(
            zh=(
                "顺着原文的顺序分成 3\N{EN DASH}10 段\N{FULLWIDTH COMMA}每段一个标题和几条要点"
                "\N{FULLWIDTH SEMICOLON}引文能跳到那一段\N{FULLWIDTH COMMA}录音能跳到那一刻。"
                "参考通义听悟的章节速览。适合长文、讲座、播客。"
            ),
            en=(
                "3\N{EN DASH}10 sections in the source's own order, each a heading and a few "
                "points; a citation goes to its passage, and in a recording to its moment. Based "
                "on the chapter overview of Alibaba's Tingwu. For long articles, lectures and "
                "podcasts."
            ),
        ),
        section_rules="""\
Write three to ten sections that follow the document's own order and parts. Each section is \
a list of one to four statements. In a document with headings, the sections are its main \
parts, each titled with its own heading in the output language, shortened if it is long. In \
a recording, or in a document without headings, the sections are the stretches where the \
topic changes, each titled by its topic.
""",
    ),
    DigestStyle.FAQ: Recipe(
        name=Words(zh="问答", en="Questions and answers"),
        description=Words(
            zh=(
                "4\N{EN DASH}8 个读者会问的问题\N{FULLWIDTH COMMA}每个都用原文回答。"
                "仿 NotebookLM 的 FAQ 和通义听悟的问答回顾。"
            ),
            en=(
                "4\N{EN DASH}8 questions a reader would ask, each answered from the source. "
                "Modelled on NotebookLM's FAQ and the Q&A review of Alibaba's Tingwu."
            ),
        ),
        section_rules="""\
Write four to eight sections, each a question that a reader of the document would ask, with \
its answer. Title each section with its question, ending with a question mark. Each section \
is a paragraph, never a list, of one to three statements that answer the question. Order the \
questions from the broadest, such as what the document is about and what it concludes, to \
the most specific. Ask only questions that the document answers.
""",
    ),
}
