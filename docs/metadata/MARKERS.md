# Intro, recap and credits markers

Markers are time ranges in a media file that the players act on: a **Skip
intro** or **Skip recap** button while the range plays, and **Next episode**
when the end credits start. The code is `framehall.markers`, a library that
Backend's jobs call; the tables, routes and job wiring belong to Backend.

## Kinds

| Kind | Meaning | Player action |
| --- | --- | --- |
| `intro` | Opening titles or theme song | Button "Skip intro" |
| `recap` | "Previously on ..." | Button "Skip recap" |
| `credits` | End credits | Button "Next episode" (last episode: "Skip credits") |
| `preview` | "Next time on ..." after the credits | Treated like credits |

Times are seconds from the start of the file, `start_seconds < end_seconds`.
Each marker records its `source` and a `confidence` from 0 to 1.

## Where markers come from

In this order; the first source that has a kind wins
(`combine_markers(manual, chapters, detected)`):

1. **Manual**: ranges an administrator set. They always win.
2. **Chapters**: named chapters in the file ("Intro", "Opening Credits",
   "Previously on", "Vorspann", "Abspann", "End Credits", "Vorschau",
   anime "OP"/"ED"). `markers_from_chapters` uses the first chapter of each
   kind and ignores generic names ("Chapter 3"), intros or recaps longer than
   5 minutes, and chapters outside the file.
3. **Detection**: audio shared by the episodes of one season.

Movies and single videos get chapter and manual markers only. Detection needs
at least two episodes of the same season.

## How detection works

1. In the worker, `fingerprint_episode` runs FFmpeg twice per episode file
   and reads two windows of one audio stream:
   - the intro window: the first quarter of the episode, at most 10 minutes;
   - the credits window: the last 6 minutes, never overlapping the intro
     window.

   FFmpeg's `chromaprint` muxer turns the audio into one 32-bit value every
   0.124 seconds. The values come back on standard output; no temporary files
   are written.
2. `detect_season` compares every episode with up to 4 following episodes.
   Two fingerprints share a stretch where, along one alignment, at least 70 %
   of the values differ in 6 bits or fewer. Gaps up to 2 seconds are bridged,
   and stretches shorter than 15 seconds do not count.
3. For each episode, the stretches it shares with its neighbours are grouped
   (starts within 3 seconds, ends within 6 seconds). The largest group gives
   the marker: the median start and end. Its confidence is the share of the
   episode's comparisons that found it. A group found by less than half of
   the comparisons is dropped, so a scene repeated only in the next
   episode's recap is not taken for the intro.
4. Starts are corrected for the fingerprint's look-ahead (2 seconds). An
   intro that starts within 3 seconds of the file start starts at 0. Credits
   that end within 3 seconds of the file end run to the end.

Intros are 15 to 150 seconds long, credits 15 seconds to 6 minutes. A
stretch longer than that means the same file twice and is ignored. These
limits and the agreement threshold are `DetectionSettings`.

### Accuracy

On generated test audio the start is within about half a second and the end
up to about a second late. Real episodes vary: intros that fade in, or that
are followed by the same music in every episode, can make a range a few
seconds longer. Players show a button for detected markers; they skip
automatically only when the user turned that on.

### Cost

Per episode, FFmpeg decodes up to 16 minutes of one audio stream; on a
recent CPU that takes a few seconds. Comparing is pure Python and takes
milliseconds per pair. Files that cannot seek (some MPEG-TS recordings)
take longer; a window that does not finish within 3 minutes gets no
fingerprint, and the episode no detected markers.

## Privacy and requirements

Fingerprints are computed and compared on the server. Nothing is sent to
AcoustID or any other service.

FFmpeg must include the `chromaprint` muxer (`ffmpeg -muxers` lists it). The
Debian and Ubuntu packages, which the Core image and CI use, include it.

## Storing results (Backend)

Fingerprints can be stored to compare new episodes later without decoding
the old ones again: `Fingerprint.to_bytes()` and
`Fingerprint.from_bytes(start_seconds, data)`, about 30 KB per episode.
`DETECTOR_VERSION` changes when detection changes enough that stored
markers with `source = fingerprint` should be recomputed.
