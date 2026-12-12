"""Encode a numbered PNG sequence or audit an existing short film with FFmpeg."""

import argparse
from fractions import Fraction
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory


def run(*args):
    proc = subprocess.run([str(x) for x in args], capture_output=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode:
        raise ValueError(proc.stderr.strip()[-1600:] or f"{args[0]} failed")
    return proc.stdout, proc.stderr


def require(ok, message):
    if not ok:
        raise ValueError(message)


def probe(file):
    """Read presentation timestamps as rational seconds, preserving nonzero starts."""
    require(file.is_file(), f"Missing input {file}")
    fields = ("stream=index,codec_type,codec_name,width,height,pix_fmt,time_base,"
              "duration_ts,avg_frame_rate,sample_rate,channels,channel_layout:"
              "frame=stream_index,best_effort_timestamp,duration,nb_samples")
    data, errors = run("ffprobe", "-v", "error", "-show_frames", "-show_streams",
                       "-show_entries", fields, "-of", "json", file.resolve())
    require(not errors.strip(), errors[-1200:])
    content = json.loads(data)
    streams = {}
    for stream in content.get("streams", []):
        kind = stream["codec_type"]
        if kind in ("video", "audio"):
            require(kind not in streams, f"Expected a single {kind} stream in {file}")
            streams[kind] = stream
    require("video" in streams, f"No video in {file}")
    for kind, stream in streams.items():
        base = Fraction(stream["time_base"])
        frames = [f for f in content.get("frames", []) if f["stream_index"] == stream["index"]]
        require(frames, f"No decoded {kind} frames in {file}")
        times = [f["best_effort_timestamp"] * base for f in frames]
        require(all(a < b for a, b in zip(times, times[1:])), f"Non-increasing {kind} timestamps")
        stream["times"] = times
        if "duration_ts" in stream:
            stream["span"] = stream["duration_ts"] * base
        elif kind == "audio":
            stream["span"] = times[-1] - times[0] + Fraction(frames[-1]["nb_samples"], int(stream["sample_rate"]))
        else:
            require("duration" in frames[-1], "Missing video end time")
            stream["span"] = times[-1] - times[0] + frames[-1]["duration"] * base
    return streams


def decode(file, streams):
    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror", "-i", file.resolve(),
           "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "null", "-"]
    if "audio" in streams:
        cmd += ["-map", "0:a:0", "-af", "astats=measure_perchannel=none:measure_overall=Peak_level",
                "-c:a", "pcm_f32le", "-f", "hash", "-hash", "sha256", "-"]
    out, log = run(*cmd)
    if "audio" in streams:
        digest = re.search(r"SHA256=([0-9a-fA-F]{64})", out)
        peak = re.search(r"Peak level dB:\s*([+-]?(?:inf|\d+(?:\.\d+)?))", log)
        require(digest and peak, "Unable to measure audio hash or sample peak")
        streams["audio"].update(sha256=digest[1], peak=peak[1])


def check(file, args):
    streams = probe(file)
    video = streams["video"]
    times = video["times"]
    size = f"{video['width']}x{video['height']}"
    require(not args.size or args.size == size, f"Expected {args.size}, saw {size}")
    require(not args.frames or len(times) == args.frames,
            f"Expected {args.frames} frames, saw {len(times)}")
    if args.fps:
        tick = Fraction(video["time_base"])
        period = 1 / args.fps
        require(tick <= period, "Timestamp resolution too coarse to check requested cadence")
        for i, t in enumerate(times):
            require(abs(t - times[0] - i * period) <= tick / 2, f"Cadence mismatch at frame {i}")
        require(abs(video["span"] - len(times) * period) <= tick, "Video duration mismatch")
    audio = streams.get("audio")
    require(not args.silent or not audio, "Unexpected soundtrack")
    require(not (getattr(args, "mix", None) or getattr(args, "sound", False)) or audio,
            "Expected a soundtrack")
    decode(file, streams)
    report = dict(file=str(args.movie), size=size, fps=video["avg_frame_rate"],
                  frames=len(times), duration_s=float(video["span"]),
                  start_s=float(times[0]), video=video["codec_name"],
                  pixel_format=video["pix_fmt"], audio=None, decoded=True)
    if audio:
        delta = audio["times"][0] - times[0]
        end = delta + audio["span"] - video["span"]
        report["audio"] = dict(codec=audio["codec_name"], sample_peak_dbfs=audio["peak"],
                               sample_rate=int(audio["sample_rate"]), channels=audio["channels"],
                               start_delta_s=float(delta), end_delta_s=float(end),
                               pcm_sha256=audio["sha256"])
        if getattr(args, "mix", None):
            tolerance = max(1 / args.fps, Fraction(1024, int(audio["sample_rate"])))
            require(max(abs(delta), abs(end)) <= tolerance,
                    f"Supply a full-length mix. Audio ends {float(end):+.4f} s from picture end")
    if args.lock:
        original = probe(args.lock)
        ref = original["video"]
        require(times == ref["times"] and video["span"] == ref["span"],
                "Video presentation times or duration changed from the locked master")
        require(bool(audio) == ("audio" in original), "Soundtrack presence changed")
        if audio:
            decode(args.lock, original)
            for key in ("sample_rate", "channels", "channel_layout", "times", "span", "sha256"):
                require(audio.get(key) == original["audio"].get(key), f"Locked audio changed ({key})")
        report["locked_timing_and_audio_match"] = True
    return report


def validate_sequence(folder, args):
    # FFmpeg can silently scale an odd frame to match the first. Check PNG IHDR first.
    expected = {f"{i:06d}.png" for i in range(args.frames)}
    actual = {p.name for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".png"}
    require(actual == expected, f"Expected exactly {args.frames} PNGs from 000000.png. "
            f"First differing names {sorted(actual ^ expected)[:4]}")
    size = args.size
    for name in sorted(actual):
        with (folder / name).open("rb") as image:
            header = image.read(24)
        require(len(header) == 24 and header[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
                f"Invalid PNG header in {name}")
        w, h = struct.unpack(">II", header[16:24])
        require(w and h and w % 2 == 0 and h % 2 == 0, f"Expected even dimensions in {name}")
        size = size or f"{w}x{h}"
        require(f"{w}x{h}" == size, f"{name} is {w}x{h}, expected {size}")


def render(args):
    folder = args.directory.resolve()
    movie = args.movie.resolve()
    require(folder.is_dir(), f"Missing frame folder {folder}")
    require(movie.suffix.lower() == ".mp4", "Choose a new .mp4 output")
    require(not movie.exists(), f"Refusing to overwrite {movie}")
    validate_sequence(folder, args)
    pattern = str(folder).replace("%", "%%") + "/%06d.png"
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-n", "-framerate", args.fps,
           "-start_number", 0, "-i", pattern]
    if args.mix or args.lock:
        audio_input = (args.mix or args.lock).resolve()
        require(audio_input.is_file(), f"Missing input {audio_input}")
        cmd += ["-i", audio_input]
    cmd += ["-map", "0:v:0", "-fps_mode", "passthrough", "-c:v", "libx264", "-crf", 16,
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]
    if args.mix:
        cmd += ["-map", "1:a:0", "-c:a", "aac", "-b:a", "256k"]
    elif args.lock:
        cmd += ["-map", "1:a:0?", "-c:a", "copy"]
    movie.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=movie.parent) as tmp:
        staged = Path(tmp) / "cut.mp4"
        run(*cmd, "-movflags", "+faststart", staged)
        result = check(staged, args)
        require(not movie.exists(), f"Refusing to overwrite {movie}")
        staged.rename(movie)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    build = commands.add_parser("render", help="Encode 000000.png onwards as a new H.264 MP4")
    build.add_argument("directory", type=Path)
    audit = commands.add_parser("check", help="Decode a film and check supplied expectations")
    for cmd in (build, audit):
        cmd.add_argument("movie", type=Path)
        cmd.add_argument("--fps", type=Fraction, required=cmd is build, help="30, 60 or 30000/1001")
        cmd.add_argument("--frames", type=int, required=cmd is build)
        cmd.add_argument("--size", help="Expected width x height, e.g. 1080x1920")
        audio = cmd.add_mutually_exclusive_group(required=cmd is build)
        audio.add_argument("--lock", type=Path, help="Keep exact master timing and decoded audio")
        audio.add_argument("--silent", action="store_true", help="Require no audio stream")
        if cmd is build:
            audio.add_argument("--mix", type=Path, help="Complete final mix starting at zero")
        else:
            audio.add_argument("--sound", action="store_true", help="Require an audio stream")
    args = parser.parse_args()
    for value in (args.fps, args.frames):
        if value is not None and value <= 0:
            parser.error("FPS and frame count must be positive")
    result = render(args) if args.action == "render" else check(args.movie, args)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, ZeroDivisionError) as exc:
        sys.exit(f"Finish failed: {exc}")
