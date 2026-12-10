"""A script-free reading copy of the current revision and its saved annotations."""

import re
from base64 import b64encode
from html import escape

from infonium.anchor import Anchor
from infonium.digest import Section
from infonium.document import PDF_MEDIA_TYPE, Figure, Heading
from infonium.highlight import Highlights
from infonium.library import Library, LibraryStore, OwnerTransaction
from infonium.note import Notes
from infonium.passage import Found
from infonium.pdf_collection import collection_of, kept_work_digests
from infonium.shelf import TranslationShelf


def citation(anchor: Anchor, document_id: str) -> str:
    words = escape(anchor.quote)
    if anchor.document_id == document_id:
        return f'<a href="#b{anchor.block_number}">{words}</a>'
    return words


def digest_html(sections: list[Section], document_id: str) -> list[str]:
    html = []
    for section in sections:
        html.append(f"<h2>{escape(section.title)}</h2>")
        for statement in section.statements:
            html.append(f"<p>{escape(statement.text)}</p>")
            html.extend(f"<q>{citation(a, document_id)}</q> " for a in statement.anchors)
    return html


def offline_book(
    store: LibraryStore, transaction: OwnerTransaction, item_id: str, language: str, english: bool
) -> str:
    library = Library(transaction)
    holding = library.holding(item_id)
    document = holding.document
    title = escape(holding.title)
    translated = {
        block.block_number: block
        for block in TranslationShelf(transaction).blocks(document.id, language)
    }
    highlights = Highlights(transaction).of_item(item_id)
    ranges: dict[int, list[tuple[int, int]]] = {}
    for shown in highlights:
        if isinstance(shown.marked.standing, Found):
            for anchor in shown.marked.standing.passage.anchors:
                ranges.setdefault(anchor.block_number, []).append((anchor.start, anchor.end))
    out = [
        '<!doctype html><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; img-src data:; style-src 'unsafe-inline'\">",
        f"<title>{title}</title><style>body{{max-width:72ch;margin:2rem auto;padding:0 1rem;"
        "font:1.1rem/1.6 system-ui;overflow-wrap:anywhere}p,blockquote{white-space:pre-wrap}"
        "img{max-width:100%}blockquote{border-inline-start:.2em solid #aaa;padding:0 1em}"
        ":target{outline:2px solid #888}</style>",
        f"<h1>{title}</h1>",
    ]
    collection = (
        collection_of(library, document.id) if document.media_type == PDF_MEDIA_TYPE else None
    )
    if collection and collection.works:
        out.append("<nav><h2>Works</h2><ol>" if english else "<nav><h2>合集篇目</h2><ol>")
        out.extend(
            f'<li><a href="#b{work.first}">{escape(work.title)}</a></li>'
            for work in collection.works
        )
        out.append("</ol></nav>")
    for number, block in enumerate(document.blocks):
        out.append(f'<section id="b{number}">')
        if isinstance(block, Figure) and block.picture:
            picture = block.picture
            data = b64encode(store.picture(picture.name).read_bytes()).decode("ascii")
            out.append(f'<img alt="" src="data:{picture.media_type};base64,{data}">')
        marked = sorted(ranges.get(number, []))
        position = 0
        parts = []
        for start, end in marked:
            if end <= position:
                continue
            parts.append(escape(block.text[position:start]))
            parts.append(f"<mark>{escape(block.text[max(position, start) : end])}</mark>")
            position = end
        parts.append(escape(block.text[position:]))
        tag = f"h{block.level}" if isinstance(block, Heading) else "p"
        out.append(f"<{tag}>{''.join(parts)}</{tag}>")
        if number in translated:
            renditions = [escape(segment.text) for segment in translated[number].segments]
            out.append(f"<blockquote>{'<br>'.join(renditions)}</blockquote>")
        out.append("</section>")
    for digest in library.kept_digests(document.id):
        out.extend(digest_html(digest.sections, document.id))
    if collection and collection.works:
        saved = kept_work_digests(library, document.id)
        for work in collection.works:
            if work.first in saved:
                out.append(f'<h2><a href="#b{work.first}">{escape(work.title)}</a></h2>')
                out.extend(digest_html(saved[work.first].sections, document.id))
    if highlights:
        out.append("<h2>Highlights</h2>" if english else "<h2>高亮</h2>")
    for shown in highlights:
        mark = shown.highlight
        passage = shown.marked.standing
        anchors = passage.passage.anchors if isinstance(passage, Found) else mark.passage.anchors
        out.extend(f"<q>{citation(a, document.id)}</q> " for a in anchors)
        out.append(f"<p>{escape(mark.comment)}</p>")
    notes = Notes(transaction)
    for listing in notes.citing(item_id):
        note = notes.shown(listing.id)
        out.append(f"<h2>{escape(note.text.title)}</h2>")
        links = {link.note_passage.id for link in note.passages}
        markdown = note.text.markdown
        body = []
        position = 0
        for match in re.finditer(r"\[([^\]\n]*)\]\(passage:([a-z0-9]{1,32})\)", markdown):
            if match[2] in links:
                body.append(escape(markdown[position : match.start()]))
                fragment = f"n{escape(note.text.id)}-{match[2]}"
                body.append(f'<a href="#{fragment}">{escape(match[1])}</a>')
                position = match.end()
        body.append(escape(markdown[position:]))
        out.append(f"<p>{''.join(body)}</p>")
        for link in note.passages:
            out.append(f'<blockquote id="n{escape(note.text.id)}-{link.note_passage.id}">')
            standing = link.marked.standing
            cited = standing.passage if isinstance(standing, Found) else link.note_passage.passage
            out.extend(f"<q>{citation(a, document.id)}</q> " for a in cited.anchors)
            out.append("</blockquote>")
    return "\n".join(out)
