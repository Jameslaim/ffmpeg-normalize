"""Check which subtitle streams end up in the output, and in which format."""

import json
import struct
import subprocess
import sys

import pytest

SRT = "1\n00:00:00,000 --> 00:00:00,500\nExample\n"


def pgs_segment(segment_type, data=b""):
    return b"PG" + struct.pack(">IIBH", 0, 0, segment_type, len(data)) + data


# A bitmap subtitle stream with an empty picture, as found on Blu-ray discs
PGS = pgs_segment(0x16, struct.pack(">HHBHBBBB", 16, 16, 0x10, 0, 0x80, 0, 0, 0))
PGS += pgs_segment(0x80)


def make_input(path, codecs):
    """Write a video with one audio track and a subtitle stream for each codec."""
    (path.parent / "text.srt").write_text(SRT)
    (path.parent / "bitmap.sup").write_bytes(PGS)
    command = ["ffmpeg", "-v", "error"]
    command += ["-f", "lavfi", "-i", "color=size=16x16:rate=5:duration=1"]
    command += ["-f", "lavfi", "-i", "sine=duration=1"]
    for codec in codecs:
        name = "bitmap.sup" if codec == "copy" else "text.srt"
        command += ["-i", str(path.parent / name)]
    command += ["-c:v", "mpeg4", "-c:a", "aac"]
    for index in range(len(codecs) + 2):
        command += ["-map", str(index)]
    for index, codec in enumerate(codecs):
        command += [f"-c:s:{index}", codec]
        command += [
            f"-metadata:s:s:{index}",
            f"language={'eng fra deu'.split()[index]}",
        ]
    subprocess.run([*command, str(path)], check=True)


def normalize(source, output, *options):
    return subprocess.run(
        [sys.executable, "-m", "ffmpeg_normalize", str(source)]
        + ["-o", str(output), *options],
        capture_output=True,
        text=True,
    )


def get_subtitles(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s", "-of", "json"]
        + ["-show_entries", "stream=codec_name:stream_tags=language", str(path)],
        capture_output=True,
        check=True,
        text=True,
    )
    return [
        (stream["codec_name"], stream["tags"]["language"])
        for stream in json.loads(result.stdout)["streams"]
    ]


@pytest.mark.parametrize(
    "source, codec, output, options, expected",
    [
        ("mp4", "mov_text", "mkv", [], "subrip"),
        ("mkv", "subrip", "mp4", [], "mov_text"),
        ("mkv", "ass", "mov", [], "mov_text"),
        ("mkv", "webvtt", "m4a", ["-vn"], "mov_text"),
        ("mkv", "subrip", "webm", ["-vn"], "webvtt"),
        ("mkv", "subrip", "mkv", ["-ofmt", "mp4", "-c:a", "aac"], "mov_text"),
    ],
)
def test_text_subtitles_are_converted_if_needed(
    tmp_path, source, codec, output, options, expected
):
    source = tmp_path / f"input.{source}"
    output = tmp_path / f"output.{output}"
    make_input(source, [codec])
    result = normalize(source, output, *options)

    assert result.returncode == 0, result.stderr
    assert get_subtitles(output) == [(expected, "eng")]
    assert f"Converting them with '{expected}'" in " ".join(result.stderr.split())
    text = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(output), "-f", "srt", "-"],
        capture_output=True,
        check=True,
        text=True,
    )
    assert text.stdout.splitlines()[2] == "Example"


@pytest.mark.parametrize("extension", ["ogg", "opus", "avi"])
def test_subtitles_are_left_out_if_unsupported(tmp_path, extension):
    source = tmp_path / "input.mkv"
    output = tmp_path / f"output.{extension}"
    make_input(source, ["subrip"])
    result = normalize(source, output)

    assert result.returncode == 0, result.stderr
    assert get_subtitles(output) == []
    assert "They will be left out." in " ".join(result.stderr.split())


def test_bitmap_subtitles_do_not_shift_language_tags(tmp_path):
    source = tmp_path / "input.mkv"
    output = tmp_path / "output.mp4"
    make_input(source, ["subrip", "copy", "ass"])
    result = normalize(source, output)

    assert result.returncode == 0, result.stderr
    assert get_subtitles(output) == [("mov_text", "eng"), ("mov_text", "deu")]


def test_supported_subtitles_are_copied_without_warning(tmp_path):
    source = tmp_path / "input.mkv"
    output = tmp_path / "output.mkv"
    make_input(source, ["subrip", "copy", "ass"])
    result = normalize(source, output)

    assert result.returncode == 0, result.stderr
    assert get_subtitles(output) == [
        ("subrip", "eng"),
        ("hdmv_pgs_subtitle", "fra"),
        ("ass", "deu"),
    ]
    assert "subtitles" not in result.stderr


@pytest.mark.parametrize(
    "options, expected",
    [
        (["-sn"], []),
        (["-e=-c:s webvtt"], [("webvtt", "eng")]),
    ],
)
def test_subtitle_options_take_precedence(tmp_path, options, expected):
    source = tmp_path / "input.mp4"
    output = tmp_path / "output.mkv"
    make_input(source, ["mov_text"])
    result = normalize(source, output, *options)

    assert result.returncode == 0, result.stderr
    assert get_subtitles(output) == expected
    assert "subtitles" not in result.stderr


def test_replaygain_works_with_subtitles(tmp_path):
    source = tmp_path / "input.mp4"
    make_input(source, ["mov_text"])
    result = normalize(source, tmp_path / "output.mkv", "--replaygain")

    assert result.returncode == 0, result.stderr
    assert get_subtitles(source) == [("mov_text", "eng")]
    assert "subtitles" not in result.stderr
