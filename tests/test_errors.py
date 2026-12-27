import subprocess
import sys

import pytest

from ffmpeg_normalize._cmd_utils import (
    FFmpegCommandError,
    describe_error,
    summarize_ffmpeg_output,
)

FFMPEG_HEADER = """Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'in.m4a':
Metadata:
major_brand     : M4A
compatible_brands: M4A isomiso2
Duration: 00:00:03.00, start: 0.000000, bitrate: 68 kb/s
Stream #0:0[0x1](und): Audio: aac (LC), 44100 Hz, mono, fltp, 64 kb/s (default)
Metadata:
handler_name    : SoundHandler
Side data:
Replay Gain: track gain - 17.440001, track peak - 0.000001,
"""


@pytest.mark.parametrize(
    "tail,expected",
    [
        (
            "[aost#0:0 @ 0x1] Unknown encoder 'x'\n"
            "[aost#0:0 @ 0x1] Error selecting an encoder\n"
            "Error opening output files: Encoder not found",
            "Unknown encoder 'x'; Error selecting an encoder",
        ),
        (
            "[AVFilterGraph @ 0xc8] No option name near '1'\n"
            "[AVFilterGraph @ 0xc8] Error parsing a filter description around: ,astats\n"
            "Error : Invalid argument",
            "No option name near '1'; Error parsing a filter description around: ,astats",
        ),
        (
            "Expected number for ar but found: x\n"
            "Error parsing options for output file out.wav.\n"
            "Error opening output files: Invalid argument",
            "Expected number for ar but found: x; Error parsing options for output file out.wav.",
        ),
    ],
)
def test_summarize_ffmpeg_output(tail, expected):
    assert summarize_ffmpeg_output(FFMPEG_HEADER + tail) == expected


LOUDNORM_JSON = """[Parsed_loudnorm_0 @ 0x7f]
{
"input_i" : "-inf",
"normalization_type" : "linear",
"target_offset" : "inf"
}
"""
PROGRESS = """frame=0
fps=0.00
stream_0_0_q=-1.0
bitrate=   0.0kbits/s
total_size=0
progress=end
"""


@pytest.mark.parametrize(
    "tail,expected",
    [
        pytest.param(
            "[matroska @ 0x5] Subtitle codec mov_text (94213) is not supported.\n"
            "[out#0/matroska @ 0x5] Could not write header: Function not implemented\n"
            + LOUDNORM_JSON
            + "frame=    0 fps=0.0 q=-1.0 Lsize=       0KiB time=00:00:00.50\n"
            + PROGRESS
            + "[aac @ 0x5] Qavg: nan\n"
            + "Conversion failed!",
            "Subtitle codec mov_text (94213) is not supported.; "
            "Could not write header: Function not implemented",
            id="error before the statistics (FFmpeg 9)",
        ),
        pytest.param(
            PROGRESS
            + "[avi @ 0x5] H.264 bitstream malformed\n"
            + "[out#0/avi @ 0x5] Error muxing a packet\n"
            + "[out#0/avi @ 0x5] video:3kB audio:2kB subtitle:0kB\n"
            + "size=      12kB time=00:00:00.12 bitrate= 815.7kbits/s\n"
            + LOUDNORM_JSON
            + "Conversion failed!",
            "H.264 bitstream malformed; Error muxing a packet",
            id="error between statistics",
        ),
        pytest.param(
            "[libopus @ 0x5] No bit rate set. Defaulting to 64000 bps.\n"
            + PROGRESS
            + "av_interleaved_write_frame(): Input/output error\n"
            + "Conversion failed!",
            "av_interleaved_write_frame(): Input/output error",
            id="warning before, error after the statistics",
        ),
        pytest.param(
            "[aost#0:0/libopus @ 0x5] [enc:libopus @ 0x6] Error while opening encoder",
            "Error while opening encoder",
            id="two component prefixes (FFmpeg 9)",
        ),
    ],
)
def test_summarize_ffmpeg_output_skips_statistics(tail, expected):
    assert summarize_ffmpeg_output(FFMPEG_HEADER + tail) == expected


def test_cli_reports_unsupported_output_codec(tmp_path):
    source = tmp_path / "input.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error"]
        + ["-f", "lavfi", "-i", "color=size=16x16:duration=1"]
        + ["-f", "lavfi", "-i", "sine=duration=1"]
        + ["-c:v", "ffv1", "-c:a", "pcm_s16le", str(source)],
        check=True,
    )
    result = subprocess.run(
        [sys.executable, "-m", "ffmpeg_normalize", str(source)]
        + ["-o", str(tmp_path / "output.webm")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "supported for WebM" in result.stderr
    assert "fps=" not in result.stderr


def test_summarize_ffmpeg_output_without_message():
    assert summarize_ffmpeg_output("") == "ffmpeg failed without an error message"


def test_ffmpeg_command_error_keeps_full_output():
    output = FFMPEG_HEADER + "Unknown encoder 'x'"
    error = FFmpegCommandError(["ffmpeg", "-i", "in.m4a"], output)
    # str() keeps the full output for callers that inspect it
    assert "Duration: 00:00:03.00" in str(error)
    assert describe_error(error) == "ffmpeg failed: Unknown encoder 'x'"


def test_cli_reports_ffmpeg_error_once(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ffmpeg_normalize",
            "tests/test.m4a",
            "-nt",
            "rms",
            "-c:a",
            "nonexistent_codec",
            "-o",
            str(tmp_path / "out.mp3"),
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert result.stderr.count("Unknown encoder 'nonexistent_codec'") == 1
    # The full ffmpeg output is only shown with --debug
    assert "Stream #0" not in result.stderr
    assert "1 of 1 file(s) failed to process: tests/test.m4a" in result.stderr
    assert "--debug" in result.stderr


@pytest.mark.parametrize(
    "value,expected",
    [
        (48000, 48000),
        ("48000", 48000),
        ("44100.0", 44100),
        ("48k", 48000),
        ("44.1k", 44100),
    ],
)
def test_parse_sample_rate(value, expected):
    from ffmpeg_normalize._ffmpeg_normalize import parse_sample_rate

    assert parse_sample_rate(value) == expected


@pytest.mark.parametrize("value", ["abc", "0", "-48000", "44100.5", "nan", "inf"])
def test_parse_sample_rate_rejects_invalid(value):
    from ffmpeg_normalize._errors import FFmpegNormalizeError
    from ffmpeg_normalize._ffmpeg_normalize import parse_sample_rate

    with pytest.raises(FFmpegNormalizeError):
        parse_sample_rate(value)


def test_cli_reports_invalid_sample_rate(tmp_path):
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "ffmpeg_normalize",
            "tests/test.m4a",
            "-ar",
            "fast",
            "-o",
            str(tmp_path / "out.wav"),
        ],
        capture_output=True,
        text=True,
    )

    assert result.returncode != 0
    assert "Invalid sample rate" in result.stderr
    assert "Traceback" not in result.stderr
