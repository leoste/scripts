"""
Encodes every video whose shorter side is over 1080 pixels to 1080p H.265 and replaces the original.

Usage: python "4k video files to 1080p.py" [folder]   (default: current folder)
Needs: ffmpeg and ffprobe (winget install ffmpeg)

First shows an overview of all videos in the folder and its subfolders; nothing changes until you type "yes".
- The shorter side decides, so portrait phone videos count the same as landscape ones.
- A non-.mp4 original (.mov, .mkv, ...) is replaced by an .mp4 of the same name; if that name is taken, it's skipped.
- The new file is written to <name>.tmp.mp4 first. The original is replaced only once the new file is complete and
  its duration matches; otherwise the original stays and is encoded again on the next run.
- Kept: first video stream, all audio (AAC is copied, other codecs become AAC 256 kbit/s), metadata, file times.
- Dropped ("Data loss" column): every other stream, such as GoPro GPS/telemetry, timecode and subtitles.
"""
import contextlib
import ctypes
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".avi"}
TEMP_SUFFIX = ".tmp.mp4"  # new files are written here first; never scanned as a video
MAX_SHORT_SIDE = 1080     # videos with a larger shorter side are encoded down to this
SCALE_FILTER = f"scale='if(gt(iw,ih),-2,{MAX_SHORT_SIDE})':'if(gt(iw,ih),{MAX_SHORT_SIDE},-2)'"
X265_ARGS = ["-c:v", "libx265", "-crf", "24", "-preset", "medium", "-tag:v", "hvc1",
             "-x265-params", "log-level=error"]
AAC_ARGS = ["-c:a", "aac", "-b:a", "256k"]

# Overview table columns: label and the largest shorter side it covers
RESOLUTIONS = [("<=720p", 720), ("1080p", 1080), ("1440p", 1440), ("4K+", float("inf"))]
UNREADABLE = "Unreadable"
GB = 1024 ** 3


@dataclass(frozen=True)
class VideoInfo:
    """What ffprobe reports about a video file."""
    short_side: int
    duration: float          # seconds
    audio_is_aac: bool       # every audio stream is AAC, or there is no audio
    has_extra_streams: bool  # streams that aren't copied: GPS/telemetry, timecode, subtitles, ...


@dataclass(frozen=True)
class Video:
    path: str
    rel_path: str            # relative to the scanned folder, for printing
    folder: str              # first folder under the scanned folder, "." for files directly in it
    size: int                # bytes
    info: VideoInfo | None   # None if ffprobe can't read it

    @property
    def resolution(self):
        """Overview table column: resolution by shorter side, or UNREADABLE."""
        if self.info is None:
            return UNREADABLE
        return next(label for label, largest in RESOLUTIONS if self.info.short_side <= largest)

    @property
    def needs_encoding(self):
        return self.info is not None and self.info.short_side > MAX_SHORT_SIDE

    @property
    def target(self):
        """Path of the encoded file: the same for an .mp4, otherwise an .mp4 next to the original."""
        base, extension = os.path.splitext(self.path)
        return self.path if extension.lower() == ".mp4" else base + ".mp4"


def probe(path):
    """Reads a video file with ffprobe. Returns None if it has no readable video stream and duration."""
    command = ["ffprobe", "-v", "error", "-show_entries",
               "stream=codec_type,codec_name,width,height:format=duration", "-of", "json", path]
    try:
        result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=120)
        report = json.loads(result.stdout)
        streams = report["streams"]
        video_stream = next(s for s in streams if s["codec_type"] == "video")
        info = VideoInfo(
            short_side=min(video_stream["width"], video_stream["height"]),
            duration=float(report["format"]["duration"]),
            audio_is_aac=all(s.get("codec_name") == "aac" for s in streams if s["codec_type"] == "audio"),
            has_extra_streams=any(s is not video_stream and s["codec_type"] != "audio" for s in streams),
        )
    except Exception:  # ffprobe failed or timed out, or its report has no video stream or duration
        return None
    return info if info.short_side > 0 and info.duration > 0 else None


def find_video_paths(root):
    """Every video file under root, sorted."""
    return sorted(os.path.join(directory, name)
                  for directory, _, names in os.walk(root) for name in names
                  if os.path.splitext(name)[1].lower() in VIDEO_EXTENSIONS
                  and not name.lower().endswith(TEMP_SUFFIX))


def read_video(path, root):
    rel_path = os.path.relpath(path, root)
    folder = rel_path.split(os.sep)[0] if os.sep in rel_path else "."
    try:
        size = os.path.getsize(path)
    except OSError:  # removed since the folder was listed
        size = 0
    return Video(path, rel_path, folder, size, probe(path))


def read_videos(paths, root):
    """Reads every video with ffprobe, showing a progress counter."""
    videos = []
    for number, path in enumerate(paths, 1):
        print(f"\rAnalyzing: {number}/{len(paths)}", end="", flush=True)
        videos.append(read_video(path, root))
    print()
    return videos


def plan(videos):
    """Splits the videos that need encoding into those to encode and those whose .mp4 name is already taken."""
    to_encode, skipped, claimed_targets = [], [], set()
    for video in videos:
        if not video.needs_encoding:
            continue
        normalized_target = os.path.normcase(video.target)
        if video.target != video.path and (os.path.exists(video.target) or normalized_target in claimed_targets):
            skipped.append(video)
        else:
            claimed_targets.add(normalized_target)
            to_encode.append(video)
    return to_encode, skipped


def gigabytes(videos):
    return sum(video.size for video in videos) / GB


def hours(videos):
    return sum(video.info.duration for video in videos if video.info) / 3600


def print_table(videos, to_encode):
    """Per folder: files, hours, GB in total and per resolution, and how many files lose streams when encoded."""
    labels = [label for label, _ in RESOLUTIONS] + [UNREADABLE]
    # only columns that have files; at least 9 wide, with 2 spaces before longer labels
    column_widths = {label: max(9, len(label) + 2)
                     for label in labels if any(v.resolution == label for v in videos)}
    losing_data = {v for v in to_encode if v.info.has_extra_streams}

    def row(name, row_videos):
        text = f"{name[:19]:<20}{len(row_videos):>6}{hours(row_videos):>7.1f}{gigabytes(row_videos):>10.1f}"
        for label, width in column_widths.items():
            text += f"{gigabytes(v for v in row_videos if v.resolution == label):>{width}.1f}"
        if losing_data:
            text += f"{sum(v in losing_data for v in row_videos):>11}"
        return text

    header = f"{'Folder':<20}{'Files':>6}{'Hours':>7}{'Total GB':>10}"
    header += "".join(f"{label:>{width}}" for label, width in column_widths.items())
    if losing_data:
        header += f"{'Data loss':>11}"
    print(header)
    print("-" * len(header))
    for folder in sorted({v.folder for v in videos}):
        print(row(folder, [v for v in videos if v.folder == folder]))
    print("-" * len(header))
    print(row("TOTAL", videos))
    if losing_data:
        print("Data loss: GPS, telemetry, timecode, subtitles")


def print_list(title, lines):
    print(f"{title}: {len(lines)}")
    for line in lines:
        print(f"  {line}")


def print_report(videos, to_encode, skipped):
    """The overview shown before asking to start: the table, then the files that need attention."""
    print()
    print_table(videos, to_encode)
    lists = [(UNREADABLE, [v.rel_path for v in videos if v.info is None]),
             ("Skipped, .mp4 already exists", [v.rel_path for v in skipped])]
    for title, lines in lists:
        if lines:
            print()
            print_list(title, lines)
    print()


def run_ffmpeg(video, temp_path):
    """Encodes video to 1080p into temp_path. Raises with ffmpeg's error message if it fails."""
    audio_args = ["-c:a", "copy"] if video.info.audio_is_aac else AAC_ARGS
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", video.path,
               "-map", "0:v:0", "-map", "0:a?", "-vf", SCALE_FILTER, *X265_ARGS, *audio_args,
               "-map_metadata", "0", "-movflags", "+faststart+use_metadata_tags", temp_path]
    result = subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        # the first error line is usually the cause; the ones after it are consequences
        reason = next((line.strip() for line in result.stderr.splitlines() if line.strip()), "")
        raise RuntimeError(f"ffmpeg: {reason}" if reason else f"ffmpeg exit code {result.returncode}")


def check_encoded(video, temp_path):
    """Raises if the new file can't be read or its duration differs from the original's, e.g. a cut-off encode."""
    encoded = probe(temp_path)
    if encoded is None:
        raise RuntimeError("can't read new file")
    if abs(encoded.duration - video.info.duration) > 1:
        raise RuntimeError(f"duration {encoded.duration:.0f} s, original {video.info.duration:.0f} s")


def copy_timestamps(source, target):
    """Gives target the access, modification and (on Windows) creation time of source."""
    times = os.stat(source)
    os.utime(target, ns=(times.st_atime_ns, times.st_mtime_ns))
    if os.name == "nt":  # the creation time can only be set through the Windows API
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = ctypes.c_void_p
        file_write_attributes, open_existing = 0x100, 3
        handle = ctypes.c_void_p(
            kernel32.CreateFileW(target, file_write_attributes, 0, None, open_existing, 0, None))
        creation_time = ctypes.c_uint64(times.st_birthtime_ns // 100 + 116444736000000000)  # 100 ns steps since 1601
        ok = kernel32.SetFileTime(handle, ctypes.byref(creation_time), None, None)
        kernel32.CloseHandle(handle)
        if not ok:
            raise OSError("can't set creation time")


def encode(video):
    """Encodes one video and puts it in place of the original. Returns the bytes freed (negative if it grew)."""
    temp_path = os.path.splitext(video.path)[0] + TEMP_SUFFIX
    try:
        run_ffmpeg(video, temp_path)
        check_encoded(video, temp_path)
        copy_timestamps(video.path, temp_path)
        new_size = os.path.getsize(temp_path)
        if video.target == video.path:
            os.replace(temp_path, video.path)   # one step: the old or the new file exists at every moment
        else:
            os.rename(temp_path, video.target)  # new file in place first, only then the original goes
            os.remove(video.path)
        return video.size - new_size
    finally:
        # Also runs on failure and Ctrl+C. Errors are ignored so they can't hide the real one; a temp file
        # left behind is overwritten when the same video is encoded next time.
        with contextlib.suppress(OSError):
            os.remove(temp_path)


def encode_all(videos):
    """Encodes the videos one by one with a progress counter, then prints the result. Returns the exit code."""
    encoded_count, freed_bytes, failures = 0, 0, []
    interrupted = False
    try:
        for number, video in enumerate(videos, 1):
            print(f"{number}/{len(videos)} {video.rel_path}", end="", flush=True)
            try:
                freed_bytes += encode(video)
            except Exception as error:
                # Windows errors repeat the full paths; the file is already named on the line
                reason = error.strerror if isinstance(error, OSError) and error.strerror else str(error)
                failures.append(f"{video.rel_path}: {reason}")
                print(f" [FAIL] {reason}")
            else:
                encoded_count += 1
                print()
    except KeyboardInterrupt:
        interrupted = True
        print("\nInterrupted.")
    print(f"\nDone: {encoded_count}/{len(videos)}, freed {freed_bytes / GB:.1f} GB")
    if failures:
        print_list("Failed", failures)
    return 1 if failures or interrupted else 0


def main():
    root = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
    for program in ("ffmpeg", "ffprobe"):
        if not shutil.which(program):
            sys.exit(f"{program} not found. Install: winget install ffmpeg")
    if not os.path.isdir(root):
        sys.exit(f"Folder not found: {root}")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # odd characters in file names can't crash printing

    print(f"Folder: {root}")
    paths = find_video_paths(root)
    if not paths:
        print("No videos found.")
        return 0
    videos = read_videos(paths, root)
    to_encode, skipped = plan(videos)
    print_report(videos, to_encode, skipped)
    if not to_encode:
        print("Nothing to encode.")
        return 0
    files = f"{len(to_encode)} file" + ("" if len(to_encode) == 1 else "s")
    print(f"To encode: {files}, {gigabytes(to_encode):.1f} GB, {hours(to_encode):.1f} h")
    if input('Replace originals? Type "yes": ').strip().lower() != "yes":
        print("Cancelled.")
        return 1
    return encode_all(to_encode)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:  # during the scan or at the question; encoding handles its own
        print("\nInterrupted.")
        sys.exit(1)
