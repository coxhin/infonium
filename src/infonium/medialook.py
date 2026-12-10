import sys
import traceback
from enum import StrEnum
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError

from infonium import lineage, media
from infonium.document import (
    OVERDUE_SOURCE,
    OVERSIZE_SOURCE,
    UNFETCHED,
    Tagged,
    ToldFailure,
    UnreadableSource,
    error_text,
)

# A look at a media page asks yt-dlp what the page holds as the fetch of the page does, but
# downloads nothing: what is found is held to the same rules, so that a page the fetch would
# refuse is told as refused. yt-dlp waits on a host however slowly it answers, so the look runs
# in a process of its own, as the fetch does, held as the fetcher is to public addresses and to
# its memory, and ended with all it started at the look's limit or as soon as the look is given
# up. It is given the page's address and a folder, which takes its report; and takes of
# infonium's environment what the fetcher takes.
LOOKER = [sys.executable, lineage.RUN_AS_MODULE, __spec__.name]
LOOK_REPORT_FILE = "look.json"
UNANSWERED = "the look at {source} ended without a report, with status {status}"


class LookReportKind(StrEnum):
    LOOKED = "looked"
    REFUSED = "refused"


class LookedRecording(Tagged):
    # What a media page tells of its recording: what it is called, what it belongs to, and how
    # long it runs where the site says.
    kind: Literal[LookReportKind.LOOKED] = LookReportKind.LOOKED
    title: str
    channel: str
    duration: float | None


class RefusedLook(Tagged):
    # Why the page is not one recording that infonium fetches, as a fetch of it would be told;
    # and what a reader other than the admin is told of it.
    kind: Literal[LookReportKind.REFUSED] = LookReportKind.REFUSED
    reason: str
    shared: str


LookReport = Annotated[LookedRecording | RefusedLook, Field(discriminator="kind")]
LOOK_REPORT = TypeAdapter(LookReport)


def looked_page(url: str, folder: Path) -> LookedRecording:
    with media.downloader_for(url, folder) as downloader, media.told_failures(downloader, url):
        found = downloader.extract_info(media.extractor_address(url), download=False)
        page = media.checked_page(found, url)
    return LookedRecording(
        title=page.title,
        channel=page.channel or page.series or page.uploader,
        duration=page.duration,
    )


def main() -> None:
    # What this module does when it is run as a program: it looks at the page it is given and
    # writes its report into the folder it is given, whatever ends the look in the words it
    # would give a reader, as the fetcher of media pages does.
    lineage.hold_data_to(media.FETCHER_MEMORY_BYTES)
    room = bytearray(media.REPORT_ROOM_BYTES)
    url, folder = sys.argv[1], Path(sys.argv[2])
    Thread(target=media.end_when_abandoned, daemon=True).start()
    try:
        report: LookReport = looked_page(url, folder)
    except MemoryError:
        del room
        traceback.print_exc()
        outgrown = OVERSIZE_SOURCE.format(source=url)
        report = RefusedLook(reason=outgrown, shared=outgrown)
    except ToldFailure as ending:
        del room
        traceback.print_exc()
        report = RefusedLook(reason=error_text(ending), shared=ending.shared)
    except Exception as ending:
        del room
        traceback.print_exc()
        report = RefusedLook(reason=error_text(ending), shared=UNFETCHED.format(source=url))
    (folder / LOOK_REPORT_FILE).write_bytes(LOOK_REPORT.dump_json(report))


def looked_apart(url: str, *, limit: float, given_up: Event) -> LookedRecording:
    # What a media page tells of its recording, as the looker reports it within the time given
    # and until the look is given up. Whatever ends the looker without its report is told as a
    # look that failed.
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        command = [*LOOKER, url, directory]
        with lineage.started_in_own_session(command, media.FETCHER_TAKES, {}) as looker:
            status = lineage.ended_within(looker, limit, given_up)
        if status is None:
            raise UnreadableSource(OVERDUE_SOURCE.format(source=url))
        unanswered = UnreadableSource(
            UNANSWERED.format(source=url, status=status), UNFETCHED.format(source=url)
        )
        if status != 0:
            raise unanswered
        try:
            report = LOOK_REPORT.validate_json((folder / LOOK_REPORT_FILE).read_bytes())
        except (OSError, ValidationError) as failure:
            raise unanswered from failure
    match report:
        case LookedRecording():
            return report
        case RefusedLook(reason=reason, shared=shared):
            raise UnreadableSource(reason, shared)


if __name__ == "__main__":
    main()
