#!/usr/bin/env python3
"""alttext-batch: write alt text and tags for images with a local vision model.

Standard library only. The model is optional: without it the tool tells you how
to install Ollama and exits. Nothing leaves the machine.
"""

from __future__ import annotations

import argparse
import base64
import csv
import glob as globmod
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff"}
DEFAULT_MODEL = "qwen2.5vl:3b"
DEFAULT_HOST = "http://127.0.0.1:11434"
MAX_ALT = 125
MAX_TAGS = 6

DEFAULT_PROMPT = (
    "Describe this image for a screen reader user.\n"
    "Answer with exactly two lines and nothing else.\n"
    "ALT: one sentence under 125 characters. Say what is visible. "
    "Do not start with 'image of' or 'a photo of'.\n"
    "TAGS: up to 6 short lowercase tags separated by commas."
)

LEADING_PHRASES = (
    "this is an image of ",
    "this is a photo of ",
    "this is a picture of ",
    "the image shows ",
    "the picture shows ",
    "the photo shows ",
    "an image of ",
    "a photo of ",
    "a picture of ",
    "image of ",
    "photo of ",
    "picture of ",
)


class OllamaError(Exception):
    """A problem talking to the local model."""


# --------------------------------------------------------------------------
# Finding images
# --------------------------------------------------------------------------


def path_key(path: Path) -> str:
    """Stable key for resume and dedupe."""
    return os.path.realpath(str(path))


def find_images(inputs: Sequence[str]) -> List[Path]:
    """Expand files, folders and globs into a sorted, de-duplicated list."""
    seen: Dict[str, Path] = {}

    def add(candidate: Path) -> None:
        if not candidate.is_file():
            return
        if candidate.suffix.lower() not in IMAGE_EXTS:
            return
        seen.setdefault(path_key(candidate), candidate)

    for raw in inputs:
        if any(ch in raw for ch in "*?["):
            for match in globmod.glob(raw, recursive=True):
                add(Path(match))
            continue
        path = Path(raw).expanduser()
        if path.is_dir():
            for match in sorted(path.rglob("*")):
                add(match)
        elif path.is_file():
            add(path)
        else:
            print("warning: no such file or directory: %s" % raw, file=sys.stderr)

    return [seen[key] for key in sorted(seen, key=lambda k: str(seen[k]).lower())]


# --------------------------------------------------------------------------
# Parsing the model answer
# --------------------------------------------------------------------------


def flatten(text: str) -> str:
    """Turn any newline into a space so a CSV row stays on one line."""
    return " ".join(text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").split())


def _field(line: str, name: str) -> Optional[str]:
    """Read 'ALT: text' or '**ALT:** text'. Return None if this is not the field."""
    stripped = line.strip().strip("*_ ").strip()
    low = stripped.lower()
    prefix = name.lower()
    if not low.startswith(prefix):
        return None
    rest = stripped[len(prefix):].lstrip()
    if rest[:1] in (":", "-", "="):
        rest = rest[1:].lstrip()
    elif rest and rest[0].isalnum():
        return None
    return rest.strip().strip("*_ ").strip()


def clean_alt(text: str) -> str:
    """Normalise one alt sentence: no filler opener, one line, about 125 chars."""
    value = flatten(text).strip().strip("\"'`").strip()
    changed = True
    while changed:
        changed = False
        low = value.lower()
        for phrase in LEADING_PHRASES:
            if low.startswith(phrase):
                value = value[len(phrase):].lstrip()
                changed = True
                break
    if not value:
        return ""
    if value[0].isalpha():
        value = value[0].upper() + value[1:]
    if len(value) > MAX_ALT:
        cut = value[:MAX_ALT]
        if " " in cut:
            cut = cut[: cut.rfind(" ")]
        value = cut.rstrip(" ,;:-")
    if value and value[-1] not in ".!?":
        value += "."
    return value


def clean_tags(raw: str) -> List[str]:
    """Lowercase, de-duplicate and cap the tag list."""
    tags: List[str] = []
    for piece in raw.replace(";", ",").split(","):
        tag = piece.strip().strip("\"'`[]()#").strip().lower()
        tag = "-".join(tag.split())
        if not tag:
            continue
        if tag in tags:
            continue
        tags.append(tag)
        if len(tags) >= MAX_TAGS:
            break
    return tags


def parse_response(text: str) -> Tuple[str, List[str]]:
    """Read ALT and TAGS from a model answer, tolerating extra prose."""
    alt_raw = ""
    tags_raw = ""
    for line in text.splitlines():
        if not line.strip():
            continue
        value = _field(line, "ALT")
        if value is not None and not alt_raw:
            alt_raw = value
            continue
        value = _field(line, "TAGS")
        if value is not None and not tags_raw:
            tags_raw = value
    if not alt_raw:
        for line in text.splitlines():
            if line.strip():
                alt_raw = line.strip()
                break
    return clean_alt(alt_raw), clean_tags(tags_raw)


# --------------------------------------------------------------------------
# Talking to Ollama
# --------------------------------------------------------------------------


def list_models(host: str, timeout: float = 5.0) -> Optional[List[str]]:
    """Return the installed model names, or None when Ollama is not reachable."""
    url = host.rstrip("/") + "/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError):
        return None
    names: List[str] = []
    for item in data.get("models") or []:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("model")
        if isinstance(name, str) and name:
            names.append(name)
    return names


def model_present(names: Sequence[str], model: str) -> bool:
    """True when the wanted model is installed, with or without a tag."""
    want = model.strip()
    want_base = want.split(":")[0]
    for name in names:
        if name == want:
            return True
        if name.split(":")[0] == want_base:
            return True
    return False


def describe_image(
    path: Path,
    prompt: str,
    model: str,
    host: str,
    timeout: float = 120.0,
) -> str:
    """Send one image to the local vision model and return its raw answer."""
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        raise OllamaError("cannot read file (%s)" % exc)
    payload = {
        "model": model,
        "prompt": prompt,
        "images": [base64.b64encode(data).decode("ascii")],
        "stream": False,
        "options": {"temperature": 0.2},
    }
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        host.rstrip("/") + "/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raise OllamaError("model returned HTTP %s" % exc.code)
    except (urllib.error.URLError, OSError) as exc:
        raise OllamaError("cannot reach %s (%s)" % (host, exc))
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise OllamaError("model returned invalid JSON")
    text = parsed.get("response")
    if not isinstance(text, str) or not text.strip():
        raise OllamaError("model returned an empty answer")
    return text


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------


def csv_row(path: Path, alt: str, tags: Sequence[str]) -> List[str]:
    """One CSV record. The csv module adds the quoting."""
    return [str(path), flatten(alt), flatten(", ".join(tags))]


def sidecar_path(image: Path) -> Path:
    """photo.jpg -> photo.alt.txt, next to the image."""
    return image.with_name(image.stem + ".alt.txt")


def load_done(csv_path: Path) -> set:
    """Paths already present in an existing CSV, for --resume."""
    done = set()
    try:
        with open(csv_path, newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            next(reader, None)
            for row in reader:
                if row:
                    done.add(os.path.realpath(row[0]))
    except OSError:
        pass
    return done


class CsvWriter:
    """Append rows one at a time so a crash keeps the finished work."""

    def __init__(self, path: Path, resume: bool = False) -> None:
        self.path = Path(path)
        self.lock = threading.Lock()
        self.done = load_done(self.path) if resume else set()
        mode = "a" if resume else "w"
        fresh = not resume or not self.path.exists() or self.path.stat().st_size == 0
        self.handle = open(self.path, mode, newline="", encoding="utf-8")
        self.writer = csv.writer(self.handle, lineterminator="\n")
        if fresh:
            self.writer.writerow(["path", "alt", "tags"])
            self.handle.flush()

    def has(self, image: Path) -> bool:
        return path_key(image) in self.done

    def write(self, image: Path, alt: str, tags: Sequence[str]) -> None:
        with self.lock:
            self.writer.writerow(csv_row(image, alt, tags))
            self.handle.flush()
            self.done.add(path_key(image))

    def close(self) -> None:
        self.handle.close()


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alttext-batch",
        description="Write alt text and tags for a folder of images with a local vision model.",
    )
    parser.add_argument("inputs", nargs="+", help="image files, folders or globs")
    parser.add_argument("--out", default="alt.csv", help="output file (default: alt.csv)")
    parser.add_argument(
        "--format",
        choices=("csv", "json", "sidecar"),
        default="csv",
        help="csv, json, or one .alt.txt next to each image",
    )
    parser.add_argument("--prompt", default=None, help="replace the built-in prompt")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
    parser.add_argument("--host", default=DEFAULT_HOST, help="Ollama address")
    parser.add_argument("--resume", action="store_true", help="skip images already in the output")
    parser.add_argument("--dry-run", action="store_true", help="list the work, call nothing")
    parser.add_argument(
        "--max-kb",
        type=int,
        default=4096,
        help="skip images larger than this many KB (default: 4096)",
    )
    parser.add_argument("--jobs", type=int, default=1, help="parallel requests (default: 1)")
    parser.add_argument("--timeout", type=float, default=120.0, help="seconds per image")
    parser.add_argument("--quiet", action="store_true", help="no per-image progress")
    return parser


def run(args: argparse.Namespace) -> int:
    images = find_images(args.inputs)
    if not images:
        print("error: no images found", file=sys.stderr)
        return 2

    prompt = args.prompt or DEFAULT_PROMPT

    if args.dry_run:
        print("prompt:")
        print(prompt)
        print("")
        print("images (%d):" % len(images))
        for image in images:
            print("  %s" % image)
        return 0

    names = list_models(args.host)
    if names is None:
        print(
            "error: no local model found. Install: https://ollama.com then: ollama pull %s"
            % args.model,
            file=sys.stderr,
        )
        return 2
    if not model_present(names, args.model):
        print(
            "error: model '%s' is not installed. Run: ollama pull %s"
            % (args.model, args.model),
            file=sys.stderr,
        )
        return 2

    writer: Optional[CsvWriter] = None
    if args.format == "csv":
        writer = CsvWriter(Path(args.out), resume=args.resume)

    rows: List[Dict[str, object]] = []
    rows_lock = threading.Lock()
    counter = {"done": 0, "skipped": 0, "failed": 0}
    counter_lock = threading.Lock()
    limit = args.max_kb * 1024

    def handle(image: Path) -> Tuple[Path, Optional[str], Optional[List[str]], Optional[str]]:
        try:
            size = image.stat().st_size
        except OSError as exc:
            return image, None, None, "cannot read file (%s)" % exc
        if limit >= 0 and size > limit:
            return image, None, None, "too large (%d KB)" % (size // 1024)
        if writer is not None and writer.has(image):
            return image, None, None, "done"
        if args.format == "sidecar" and args.resume and sidecar_path(image).exists():
            return image, None, None, "done"
        try:
            answer = describe_image(image, prompt, args.model, args.host, args.timeout)
        except OllamaError as exc:
            return image, None, None, str(exc)
        alt, tags = parse_response(answer)
        if not alt:
            return image, None, None, "empty answer"
        return image, alt, tags, None

    def record(
        image: Path,
        alt: Optional[str],
        tags: Optional[List[str]],
        problem: Optional[str],
    ) -> None:
        with counter_lock:
            if problem == "done":
                counter["skipped"] += 1
                return
            if problem:
                counter["failed"] += 1
                print("error: %s: %s" % (image, problem), file=sys.stderr)
                return
            counter["done"] += 1
            if not args.quiet:
                print("[%d/%d] %s" % (counter["done"], len(images), image), file=sys.stderr)
        assert alt is not None
        assert tags is not None
        if writer is not None:
            writer.write(image, alt, tags)
        elif args.format == "sidecar":
            sidecar_path(image).write_text(
                "%s\n\ntags: %s\n" % (alt, ", ".join(tags)), encoding="utf-8"
            )
        else:
            with rows_lock:
                rows.append({"path": str(image), "alt": alt, "tags": tags})

    jobs = max(1, args.jobs)
    if jobs == 1:
        for image in images:
            record(*handle(image))
    else:
        with ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(handle, image) for image in images]
            for future in as_completed(futures):
                record(*future.result())

    if writer is not None:
        writer.close()
    if args.format == "json":
        Path(args.out).write_text(
            json.dumps(rows, indent=2, ensure_ascii=True) + "\n", encoding="utf-8"
        )
        print("wrote %d rows to %s" % (len(rows), args.out))
    elif args.format == "sidecar":
        print("wrote %d sidecar files" % counter["done"])
    else:
        print("wrote %d rows to %s" % (counter["done"], args.out))

    if counter["skipped"]:
        print("skipped %d already done" % counter["skipped"], file=sys.stderr)
    if counter["failed"]:
        print("%d images failed" % counter["failed"], file=sys.stderr)
        return 1
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return run(args)


if __name__ == "__main__":
    raise SystemExit(main())
