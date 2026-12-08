import re
import shutil
import struct
import subprocess
import time
from collections.abc import Callable, Generator, Iterator
from contextlib import closing, contextmanager
from fractions import Fraction
from pathlib import Path
from statistics import median_low
from tempfile import TemporaryFile
from typing import IO, Annotated

from pydantic import BaseModel, Field

from infonium import lineage
from infonium.document import WORD_GAP, MediaType, Seconds, UnreadableSource

# The sound of a recording is heard as AAC in an MP4 file, which ffmpeg decodes for a speech
# recogniser and a speaker engine. Most sites already serve this coding, so their sound is heard
# as it is. The library keeps the sound coded for speech: Opus in one channel at 24 kilobits a
# second, in an MP4 file, a fifth of the AAC that most sites serve. A sound that comes coded
# and written as the library keeps one, as an upload read again does, is heard and kept as it
# is. Chrome and Firefox play either in an audio element, and Safari AAC; caniuse marks Safari
# on iOS as playing Opus in full from 18.4 on. The index of samples of either leads a seek to
# the exact frame.
AUDIO_MEDIA_TYPE = "audio/mp4"
HEARD_SOUND_FILE = "sound.m4a"
KEPT_SOUND_FILE = "kept.m4a"
AAC = "aac"
OPUS = "opus"
SPEECH_CHANNELS = 1
SPEECH_BIT_RATE = 24_000
# The most bits a file of sound coded as the library keeps one holds for a second of its sound:
# twice the rate it is coded at. The coder holds its sound near that rate, and the index adds
# more the shorter the file is; one shorter than about a third of a second holds more than this,
# and is coded anew when it is read again.
KEPT_BIT_RATE_BOUND = 2 * SPEECH_BIT_RATE
# ffmpeg's reader for MP4 files, by the name ffprobe gives it.
MP4_READER = "mov,mp4,m4a,3gp,3g2,mj2"
# The profiles of AAC that every one of those browsers plays, by the names ffprobe gives
# them. Of the others, Firefox plays LD as silence and ELD not at all.
PLAYED_PROFILES = frozenset({"LC", "HE-AAC", "HE-AACv2"})
VORBIS = "vorbis"

# A file that is taken for a recording may be anything, and ffmpeg and ffprobe do what a
# file tells them. So they are pointed at one in a single way. The file stands on their
# standard input, so no name of it reaches them to be read as an option or an address. They
# open nothing but files of this machine. And they read only the containers of a recording,
# each by the name of ffmpeg's reader for it: the kinds of audio and video that a file's
# bytes can be told to be. A file of another kind may be a script that sends its reader to
# other files.
STANDARD_INPUT = "/dev/stdin"
LOCAL_FILE = "file"
OGG = "ogg"
WAV = "wav"
RECORDING_FORMATS = f"aac,aiff,amr,asf,avi,flac,flv,matroska,mov,mp3,mpeg,{OGG},{WAV}"
PROTOCOL_WHITELIST = "-protocol_whitelist"
HELD_TO_RECORDINGS = [PROTOCOL_WHITELIST, LOCAL_FILE, "-format_whitelist", RECORDING_FORMATS]
# ffmpeg and ffprobe take, of infonium's environment, only the PATH they are found on. What
# else they read colours their log, writes a report of their run, or serves fonts, presets and
# protocols that these commands do not use.
FFMPEG_TAKES = re.compile(lineage.SEARCH_PATH)
# The sound of a file with several is its first.
FIRST_SOUND = "a:0"
# ffprobe reading the first sound of the recording on its standard input; what it is asked
# of that sound follows.
FFPROBE = [
    "ffprobe",
    "-v",
    "error",
    *HELD_TO_RECORDINGS,
    "-i",
    STANDARD_INPUT,
    "-select_streams",
    FIRST_SOUND,
]
# A report is answered from the index of a file, and from no more of the sound than its
# first sixteen packets: enough to show that the sound holds any and, where they are
# decoded, how much sound a packet holds, whatever is trimmed from the first.
FIRST_PACKETS = "%+#16"
REPORT_OF = ["-show_error", "-of", "json", "-read_intervals", FIRST_PACKETS, "-show_entries"]
# ffprobe ends with this status when it cannot read a file. Its report then says why without
# the name the file stands under, which the line it writes of the file begins with. It ends
# with the same status where it cannot start the decoder of one of the file's streams; then
# it says nothing and leaves its report as it began it, without the mark that closes one.
# Where it refuses one of its options, it ends with that status too, without a report, and
# says why.
UNREADABLE_STATUS = 1
REPORT_CLOSE = b"}"
UNDECODED_STREAM = "ffmpeg cannot decode one of its streams"
SOUND_ENTRIES = (
    "format=format_name,nb_streams,bit_rate:stream=codec_name,profile,channels:packet=size"
)
COPY_ENTRIES = "stream=start_pts,time_base,sample_rate:frame=nb_samples"
LENGTH_ENTRIES = "format=duration"
TITLE_ENTRIES = "format=format_name:format_tags=title:stream_tags=title"
# The time of every packet of the sound, in ticks of its track's clock, one to a line.
PACKET_TIMES = ["-of", "default=nokey=1:noprint_wrappers=1", "-show_entries", "packet=dts"]
# ffmpeg reading the first sound of the recording on its standard input; what it is to make
# of that sound follows.
FFMPEG = [
    "ffmpeg",
    "-nostdin",
    "-v",
    "error",
    *HELD_TO_RECORDINGS,
    "-i",
    STANDARD_INPUT,
    "-map",
    f"0:{FIRST_SOUND}",
]
# ffmpeg begins a line it writes with the part of itself that writes it and where that part
# lies in its memory, as in "[aac @ 0x5581d0a0] ", which tells a person nothing.
COMPLAINER = re.compile(r"^(?:\[[^\[\]]* @ (?:0x)?[0-9a-f]+\] )+")
# The sound is written alone: without the chapters of its file, which would be a stream of
# their own, and with the index of samples before the sound, so that a player need not read
# to the end of the file before it can play or seek.
SOUND_ALONE = [*FFMPEG, "-y", "-map_chapters", "-1", "-movflags", "+faststart"]
# The timeline of a recording is the one its picture and its captions keep: where the sound
# starts late or breaks off, silence stands in the gap. Sound that is coded anew goes through
# this filter, which puts that silence in.
ON_THE_TIMELINE = "aresample=async=1:first_pts=0"
COPIED = ["-c:a", "copy"]
CODED_ANEW = ["-c:a", AAC, "-af", ON_THE_TIMELINE]
# Sound coded for speech is written as MP4: the writer that a name ending in .m4a picks does not
# take Opus. Opus codes at 48 kHz whatever rate it is given; given another, ffmpeg counts the
# track's time in ticks of that rate and reads the file's first moments a few milliseconds late.
# Its rate is constrained, so that the sound holds about as many bits a second whatever it is.
OPUS_SAMPLE_RATE = 48_000
CODED_FOR_SPEECH = [
    *("-ac", str(SPEECH_CHANNELS), "-ar", str(OPUS_SAMPLE_RATE)),
    *("-c:a", "libopus", "-b:a", str(SPEECH_BIT_RATE), "-vbr", "constrained", "-f", "mp4"),
]
# An MP4 file is a row of boxes, each led by its length and its kind. A file of sound the
# library writes holds at its top, in this order, its kind, its index, an empty box of room that
# the writer leaves, and its sound, and nothing after its sound.
BOX_HEAD = struct.Struct(">I4s")
ROOM_BOX = b"free"
KEPT_LAYOUT = [b"ftyp", b"moov", ROOM_BOX, b"mdat"]
EMPTY_ROOM = BOX_HEAD.size
# The sound is decoded and nothing is written. Told so, ffmpeg ends with a failing status
# at the first packet it cannot decode; otherwise it goes on without the packet.
DECODED_FOR_NOTHING = ["-xerror", "-f", "null", "-"]
# The first packet of the sound, as ffmpeg's reader for its file cuts it, is written out as
# it stands.
FIRST_PACKET = ["-c:a", "copy", "-frames:a", "1", "-f", "data", "-"]
# The twelve bits with which the ADTS header of an AAC frame begins, in hexadecimal.
ADTS_SYNCWORD = "fff"
# The longest a look into a file may take, by ffprobe or ffmpeg, and the longest ffmpeg may
# take over decoding or writing its sound.
PROBE_LIMIT_SECONDS = 60.0
CONVERSION_LIMIT_SECONDS = 1800.0


class ProbeError(BaseModel):
    string: str


class FailedProbe(BaseModel):
    # What ffprobe reports of a file it cannot read.
    error: ProbeError


class SoundStream(BaseModel):
    # The coding of a sound, the profile of that coding and how many channels the sound has.
    # ffprobe leaves unnamed what ffmpeg does not know.
    codec_name: str | None = None
    profile: str | None = None
    channels: int | None = None


class SoundPacket(BaseModel):
    size: int


class FileKind(BaseModel):
    # The kind of a file, by the name of ffmpeg's reader for it, how many streams it holds and
    # how many bits it holds for a second of what it plays, where ffprobe can tell.
    format_name: str
    nb_streams: int
    bit_rate: int | None = None


class SoundProbe(BaseModel):
    # ffmpeg's reader for a file, the file's first sound, and the first packets of that sound,
    # where the file has them.
    format: FileKind
    streams: list[SoundStream]
    packets: list[SoundPacket]

    def is_coded_as_kept(self) -> bool:
        # Whether the file holds nothing but a sound coded as the library keeps one, in no more
        # bits than such a file holds.
        coded = [(sound.codec_name, sound.channels) for sound in self.streams]
        return (
            self.format.format_name == MP4_READER
            and self.format.nb_streams == 1
            and coded == [(OPUS, SPEECH_CHANNELS)]
            and self.format.bit_rate is not None
            and self.format.bit_rate <= KEPT_BIT_RATE_BOUND
        )


class CopiedStream(BaseModel):
    # What the index of a copy tells of its track: when it starts, in ticks of the track's
    # clock, how long a tick lasts in seconds, and how many samples a second the sound has.
    start_pts: int
    time_base: Fraction
    sample_rate: int


class DecodedPacket(BaseModel):
    # How many samples a packet holds once it is decoded.
    nb_samples: int


class CopyProbe(BaseModel):
    # A copy of sound holds that sound: one track. Its first packets are decoded, those of
    # them that can be.
    streams: Annotated[list[CopiedStream], Field(min_length=1)]
    frames: list[DecodedPacket]


class FileLength(BaseModel):
    duration: Seconds


class LengthProbe(BaseModel):
    format: FileLength


class StreamTags(BaseModel):
    tags: dict[str, str] = {}


class FileTags(BaseModel):
    # The tags of a file that were asked for, each under the name its kind of file gives it,
    # and ffmpeg's reader for that kind.
    format_name: str
    tags: dict[str, str] = {}


class TagProbe(BaseModel):
    # The tags of a file, and those of its first sound where it has one.
    format: FileTags
    streams: list[StreamTags]


class AudioTrack(BaseModel):
    # A sound of a recording: the sound that is heard, which audio_track makes, or the sound
    # that is kept, which kept_meanwhile makes of it. Each vouches for what it makes: its coding
    # is one that Chrome and Firefox play, and it starts at zero, runs without a break and decodes
    # whole, so a count of its samples is a time from its start. Players and recognisers do not
    # agree about a file that tells a late start or a break only by the times of its packets, and
    # at a packet they cannot decode one stops and another goes on without it.
    file: Path
    media_type: MediaType


@contextmanager
def started_on(
    file: Path, command: list[str], stdout: int | IO[bytes], stderr: int | IO[bytes]
) -> Iterator[subprocess.Popen[bytes]]:
    # One of the programs at work on a recording, which is handed to it as its standard
    # input. Started in any other way, it would read whatever this process has for a
    # standard input.
    with (
        file.open("rb") as recording,
        lineage.started(
            command, FFMPEG_TAKES, {}, stdin=recording, stdout=stdout, stderr=stderr
        ) as program,
    ):
        yield program


@contextmanager
def output_of(
    file: Path, command: list[str], raised_for: Callable[[int, bytes], Exception]
) -> Iterator[IO[bytes]]:
    # What one of the programs writes when it is run on a recording, read as it comes. Its
    # complaints go to a file: a pipe that nobody reads would fill and stall it. Once its
    # reader is through the output, a program that failed raises what the caller makes of
    # its status and its complaints.
    with (
        TemporaryFile() as complaints,
        started_on(file, command, stdout=subprocess.PIPE, stderr=complaints) as program,
    ):
        if program.stdout is None:
            raise RuntimeError(f"{command[0]} was started without a pipe for its output")
        yield program.stdout
        status = program.wait()
        if status != 0:
            complaints.seek(0)
            raise raised_for(status, complaints.read())


def run_on(file: Path, command: list[str], limit: float) -> subprocess.CompletedProcess[bytes]:
    # What one of the programs does when it is run on a recording, within a time.
    with started_on(file, command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as program:
        written, complaints = program.communicate(timeout=limit)
    return subprocess.CompletedProcess(command, program.returncode, written, complaints)


# What a reader is told of a recording that ffprobe cannot read, with what ffprobe said of it;
# a reader other than the admin, without.
UNREAD_RECORDING = "infonium cannot read the recording"


def probed[Report: BaseModel](file: Path, entries: str, report: type[Report]) -> Report:
    # A file that ffprobe cannot read is a source with nothing to read. An ffprobe that ends
    # without an answer for any other reason fails as a program.
    done = run_on(file, [*FFPROBE, *REPORT_OF, entries], PROBE_LIMIT_SECONDS)
    closed = done.stdout.rstrip().endswith(REPORT_CLOSE)
    if done.returncode == UNREADABLE_STATUS and (closed or not done.stderr):
        failure = (
            FailedProbe.model_validate_json(done.stdout).error.string
            if closed
            else UNDECODED_STREAM
        )
        raise UnreadableSource(f"{UNREAD_RECORDING}: {failure}", UNREAD_RECORDING)
    done.check_returncode()
    return report.model_validate_json(done.stdout)


def own_title(file: Path) -> str:
    # The title a recording carries in the tags of its file, and no words where it carries
    # none. An Ogg file carries its tags in the comments of its sound. In a file of another
    # kind, a title on the sound names its track, such as "English".
    probe = probed(file, TITLE_ENTRIES, TagProbe)
    commented = probe.streams if probe.format.format_name == OGG else []
    titles = [
        *probe.format.tags.values(),
        *(title for sound in commented for title in sound.tags.values()),
    ]
    return WORD_GAP.join("".join(titles).split())


def packet_times(file: Path) -> Generator[int]:
    # The time of each packet of the sound, as ffprobe writes it: the times of a day of
    # sound, held all at once, fill most of a gigabyte. ffprobe is ended when its reader is
    # done with it, and held to its limit as each time comes.
    command = [*FFPROBE, *PACKET_TIMES]
    began = time.monotonic()
    with output_of(
        file,
        command,
        lambda status, complaints: subprocess.CalledProcessError(
            status, command, stderr=complaints
        ),
    ) as listing:
        for line in listing:
            if time.monotonic() - began > PROBE_LIMIT_SECONDS:
                raise subprocess.TimeoutExpired(command, PROBE_LIMIT_SECONDS)
            yield int(line)


def has_plain_timeline(copy: CopyProbe, times: Iterator[int]) -> bool:
    # Whether a copy starts at zero and runs without a break: each of its packets stands
    # within one packet's length of where its number puts it after the first, a packet
    # lasting as long as the sound it holds. A track whose times jump ahead and later fall
    # back does not run so, though it lasts as long as its packets do; nor does one whose
    # packets stand evenly, but further apart than they last.
    track = copy.streams[0]
    held = [packet.nb_samples for packet in copy.frames]
    # Where none of the first packets can be decoded, how long a packet lasts is not known.
    if track.start_pts != 0 or not held:
        return False
    length = float(median_low(held) / (track.sample_rate * track.time_base))
    first = next(times)
    # No more times are taken than up to the first packet that is out of its place.
    return all(
        abs(tick - first - number * length) <= length for number, tick in enumerate(times, 1)
    )


def has_adts_headers(file: Path) -> bool:
    # Whether the AAC of a file begins with an ADTS header, as it does where every frame
    # carries one and so tells where it ends. A sound with anything before its first frame is
    # taken for one without headers.
    first = run_on(file, [*FFMPEG, *FIRST_PACKET], PROBE_LIMIT_SECONDS)
    first.check_returncode()
    return first.stdout.hex().startswith(ADTS_SYNCWORD)


def audio_track(file: Path, directory: Path) -> AudioTrack:
    probe = probed(file, SOUND_ENTRIES, SoundProbe)
    if not probe.streams or not probe.packets:
        raise UnreadableSource("no sound in the recording")
    coded = probe.streams[0]
    if coded.codec_name is None:
        raise UnreadableSource("no sound infonium can read in the recording")
    # A WAV file gives its sound one size of block, so a coding whose frames differ in size has
    # to mark where each ends, as MP3 does and AAC with ADTS headers. Vorbis does not, nor does
    # AAC without those headers, and ffmpeg's reader for WAV then cuts such sound where its
    # bytes happen to look like the start of a frame: it keeps little or nothing of it, often
    # without failing.
    if probe.format.format_name == WAV and (
        coded.codec_name == VORBIS or (coded.codec_name == AAC and not has_adts_headers(file))
    ):
        raise UnreadableSource(
            "infonium cannot read this WAV file: its compressed sound does not mark where each "
            "frame ends, and ffmpeg reads such sound only in part; give the recording as M4A, "
            "as Ogg or as an uncompressed WAV"
        )
    audio = AudioTrack(file=directory / HEARD_SOUND_FILE, media_type=AUDIO_MEDIA_TYPE)
    # A sound coded as the library keeps one, from zero and without a break, is heard as it is,
    # byte for byte, so that kept_meanwhile keeps it as it is where its file is also written as
    # the library writes one, as an upload read again is.
    if probe.is_coded_as_kept() and runs_whole_from_zero(file):
        shutil.copyfile(file, audio.file)
        return audio
    # Named as a file, the place the sound is written to cannot be read as anything else.
    sound = f"{LOCAL_FILE}:{audio.file}"
    # A copy is heard only where it is all that the heard sound must be. Sound coded anew is
    # that by the way it is made: the filter sets it on the timeline, and the coder writes
    # no packet that cannot be decoded, in a profile that is played.
    if coded.codec_name == AAC and coded.profile in PLAYED_PROFILES:
        run_on(file, [*SOUND_ALONE, *COPIED, sound], CONVERSION_LIMIT_SECONDS).check_returncode()
        if runs_whole_from_zero(audio.file):
            return audio
    run_on(file, [*SOUND_ALONE, *CODED_ANEW, sound], CONVERSION_LIMIT_SECONDS).check_returncode()
    return audio


def runs_whole_from_zero(file: Path) -> bool:
    # Whether the sound of a file starts at zero, runs without a break and decodes whole.
    copy = probed(file, COPY_ENTRIES, CopyProbe)
    with closing(packet_times(file)) as times:
        plain = has_plain_timeline(copy, times)
    decoding = [*FFMPEG, *DECODED_FOR_NOTHING]
    return plain and run_on(file, decoding, CONVERSION_LIMIT_SECONDS).returncode == 0


def holds_index_first(file: Path) -> bool:
    # Whether an MP4 file is laid out at its top as the files the library writes are: not with its
    # index after its sound, nor with its sound in fragments, nor with anything in its room or
    # after its sound. The walk reads the head of each box in the order of that layout and stops
    # at the first that is out of it. ffprobe, which reads the file, does not tell the order of its
    # boxes.
    size = file.stat().st_size
    with file.open("rb") as content:
        for kind in KEPT_LAYOUT:
            start = content.tell()
            head = content.read(BOX_HEAD.size)
            if len(head) < BOX_HEAD.size:
                return False
            length, found = BOX_HEAD.unpack(head)
            if found != kind or (found == ROOM_BOX and length != EMPTY_ROOM):
                return False
            content.seek(start + length)
        return content.tell() == size


class KeptAsHeard:
    # The heard sound, kept as it is: it is coded and written as the library keeps one already.
    def __init__(self, sound: AudioTrack) -> None:
        self.sound = sound

    def raise_failure(self) -> None:
        # Nothing is coded, so nothing has failed.
        pass

    def coded(self) -> AudioTrack:
        return self.sound


class CodedForKeeping:
    # The sound the library keeps of a recording, which ffmpeg codes from the heard sound while
    # the caller goes on, saying what goes wrong in the file of its complaints.
    def __init__(
        self, sound: AudioTrack, coder: subprocess.Popen[bytes], complaints: IO[bytes]
    ) -> None:
        self.sound = sound
        self.coder = coder
        self.complaints = complaints

    def raise_failure(self) -> None:
        # A coding that has failed raises what ffmpeg said of it, so that the caller spends no
        # more work on the recording.
        if self.coder.poll() not in (None, 0):
            self.complaints.seek(0)
            failed = self.complaints.read()
            raise subprocess.CalledProcessError(
                self.coder.returncode, self.coder.args, stderr=failed
            )

    def coded(self) -> AudioTrack:
        # The kept sound, once ffmpeg has coded it. Asked for it, ffmpeg may go on coding for as
        # long as any conversion may take.
        self.coder.wait(CONVERSION_LIMIT_SECONDS)
        self.raise_failure()
        return self.sound


# The sound the library keeps of a recording, which the caller of kept_meanwhile asks for once
# it has heard the recording.
type KeptSound = KeptAsHeard | CodedForKeeping


@contextmanager
def kept_meanwhile(heard: AudioTrack, directory: Path) -> Iterator[KeptSound]:
    # The sound the library keeps of a recording, the heard sound coded for speech, coded while
    # the caller hears the heard sound. It keeps the timeline of the heard sound, so the times
    # of the words heard are times of the sound a reader plays. A coding still under way when
    # the caller is done, as when its hearing fails, is ended. A heard sound coded and written as
    # the library keeps one already is kept as it is: coded anew, it would lose a little more
    # each time it is read again, and be kept under another name.
    probe = probed(heard.file, SOUND_ENTRIES, SoundProbe)
    if probe.is_coded_as_kept() and holds_index_first(heard.file):
        yield KeptAsHeard(heard)
        return
    kept = AudioTrack(file=directory / KEPT_SOUND_FILE, media_type=AUDIO_MEDIA_TYPE)
    written = [*SOUND_ALONE, *CODED_FOR_SPEECH, f"{LOCAL_FILE}:{kept.file}"]
    with (
        TemporaryFile() as complaints,
        started_on(heard.file, written, stdout=subprocess.DEVNULL, stderr=complaints) as coder,
    ):
        yield CodedForKeeping(kept, coder, complaints)


def audio_length(audio: AudioTrack) -> float:
    # How long a sound of a recording lasts, in seconds.
    return probed(audio.file, LENGTH_ENTRIES, LengthProbe).format.duration
