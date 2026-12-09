"""Tests for alttext-batch. No network: a fake Ollama runs on localhost."""

import csv
import io
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import alttext_batch as ab  # noqa: E402

FAKE = {
    "models": ["qwen2.5vl:3b"],
    "response": "ALT: A red bicycle leans on a brick wall.\nTAGS: bicycle, wall, red",
    "calls": [],
}


class Handler(BaseHTTPRequestHandler):
    def _json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/tags":
            self._json(200, {"models": [{"name": n} for n in FAKE["models"]]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        FAKE["calls"].append(payload)
        self._json(200, {"response": FAKE["response"]})

    def log_message(self, *args):
        pass


def make_image(folder, name, size=32):
    path = Path(folder) / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * size)
    return path


class TestFindImages(unittest.TestCase):
    def test_recursive_dedupe_and_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_image(root, "a.JPG")
            make_image(root, "sub/b.png")
            (root / "notes.txt").write_text("no", encoding="utf-8")
            found = ab.find_images([str(root), str(root / "a.JPG")])
            self.assertEqual([p.name for p in found], ["a.JPG", "b.png"])

    def test_glob_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_image(root, "one.png")
            make_image(root, "two.jpg")
            found = ab.find_images([str(root / "*.png")])
            self.assertEqual([p.name for p in found], ["one.png"])

    def test_missing_path_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            found = ab.find_images([str(Path(tmp) / "nope.jpg")])
            self.assertEqual(found, [])

    def test_extension_filter_is_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_image(root, "x.WEBP")
            make_image(root, "y.tiff")
            make_image(root, "z.svg")
            found = ab.find_images([str(root)])
            self.assertEqual(sorted(p.name for p in found), ["x.WEBP", "y.tiff"])


class TestParsing(unittest.TestCase):
    def test_normal_answer(self):
        alt, tags = ab.parse_response(
            "ALT: A red bicycle leans on a brick wall.\nTAGS: bicycle, wall, red"
        )
        self.assertEqual(alt, "A red bicycle leans on a brick wall.")
        self.assertEqual(tags, ["bicycle", "wall", "red"])

    def test_prose_before_fields(self):
        text = "Sure! Here is the answer.\n\nALT: Two dogs run on sand.\nTAGS: dogs, beach"
        alt, tags = ab.parse_response(text)
        self.assertEqual(alt, "Two dogs run on sand.")
        self.assertEqual(tags, ["dogs", "beach"])

    def test_markdown_bold_prefixes(self):
        alt, tags = ab.parse_response("**ALT:** A blue door.\n**TAGS:** door, blue")
        self.assertEqual(alt, "A blue door.")
        self.assertEqual(tags, ["door", "blue"])

    def test_missing_tags(self):
        alt, tags = ab.parse_response("ALT: A single chair in an empty room.")
        self.assertEqual(alt, "A single chair in an empty room.")
        self.assertEqual(tags, [])

    def test_fallback_to_first_line(self):
        alt, tags = ab.parse_response("A cat sleeps on a keyboard.\nSome extra words.")
        self.assertEqual(alt, "A cat sleeps on a keyboard.")
        self.assertEqual(tags, [])

    def test_leading_phrase_removed(self):
        self.assertEqual(ab.clean_alt("image of a cat"), "A cat.")
        self.assertEqual(ab.clean_alt("This is a photo of a bridge at night"), "A bridge at night.")

    def test_long_alt_is_cut_at_a_word(self):
        alt = ab.clean_alt("word " * 60)
        self.assertLessEqual(len(alt), 126)
        self.assertTrue(alt.endswith("."))
        self.assertNotIn("wor.", alt)

    def test_tags_are_normalised(self):
        tags = ab.clean_tags("Bicycle, #Wall, red, red, , golden retriever")
        self.assertEqual(tags, ["bicycle", "wall", "red", "golden-retriever"])

    def test_tags_are_capped(self):
        tags = ab.clean_tags("a, b, c, d, e, f, g, h")
        self.assertEqual(len(tags), 6)

    def test_flatten_newlines(self):
        self.assertEqual(ab.flatten("one\ntwo\r\nthree"), "one two three")


class TestCsv(unittest.TestCase):
    def test_quoting_of_comma_and_quote(self):
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(
            ab.csv_row(Path("a.png"), 'A sign says "hello", loudly', ["sign", "text"])
        )
        line = buffer.getvalue()
        self.assertIn('"A sign says ""hello"", loudly"', line)
        self.assertTrue(line.endswith("\n"))

    def test_newline_in_alt_stays_on_one_row(self):
        row = ab.csv_row(Path("a.png"), "first line\nsecond line", ["x"])
        self.assertEqual(row[1], "first line second line")


class TestModelCheck(unittest.TestCase):
    def test_exact_and_untagged_match(self):
        names = ["qwen2.5vl:3b", "llama3:8b"]
        self.assertTrue(ab.model_present(names, "qwen2.5vl:3b"))
        self.assertTrue(ab.model_present(names, "qwen2.5vl"))
        self.assertFalse(ab.model_present(names, "llava:7b"))


class TestCli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.host = "http://127.0.0.1:%d" % cls.server.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        FAKE["models"] = ["qwen2.5vl:3b"]
        FAKE["response"] = "ALT: A red bicycle leans on a brick wall.\nTAGS: bicycle, wall, red"
        FAKE["calls"] = []
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_help_exits_zero(self):
        with self.assertRaises(SystemExit) as caught:
            ab.main(["--help"])
        self.assertEqual(caught.exception.code, 0)

    def test_dry_run_calls_nothing(self):
        image = make_image(self.root, "a.png")
        code = ab.main([str(image), "--dry-run", "--host", self.host])
        self.assertEqual(code, 0)
        self.assertEqual(FAKE["calls"], [])

    def test_end_to_end_csv(self):
        image = make_image(self.root, "a.png")
        out = self.root / "alt.csv"
        code = ab.main([str(image), "--out", str(out), "--host", self.host, "--quiet"])
        self.assertEqual(code, 0)
        rows = list(csv.reader(out.open(encoding="utf-8")))
        self.assertEqual(rows[0], ["path", "alt", "tags"])
        self.assertEqual(rows[1][1], "A red bicycle leans on a brick wall.")
        self.assertEqual(rows[1][2], "bicycle, wall, red")
        self.assertEqual(len(FAKE["calls"]), 1)
        self.assertIn("images", FAKE["calls"][0])

    def test_resume_skips_finished_rows(self):
        image = make_image(self.root, "a.png")
        out = self.root / "alt.csv"
        ab.main([str(image), "--out", str(out), "--host", self.host, "--quiet"])
        code = ab.main(
            [str(image), "--out", str(out), "--host", self.host, "--quiet", "--resume"]
        )
        self.assertEqual(code, 0)
        rows = list(csv.reader(out.open(encoding="utf-8")))
        self.assertEqual(len(rows), 2)
        self.assertEqual(len(FAKE["calls"]), 1)

    def test_oversized_image_is_skipped(self):
        image = make_image(self.root, "big.png", size=2048)
        out = self.root / "alt.csv"
        code = ab.main(
            [str(image), "--out", str(out), "--host", self.host, "--quiet", "--max-kb", "0"]
        )
        self.assertEqual(code, 1)
        self.assertEqual(FAKE["calls"], [])
        rows = list(csv.reader(out.open(encoding="utf-8")))
        self.assertEqual(len(rows), 1)

    def test_missing_model_exits_two(self):
        FAKE["models"] = []
        image = make_image(self.root, "a.png")
        code = ab.main([str(image), "--host", self.host, "--quiet"])
        self.assertEqual(code, 2)
        self.assertEqual(FAKE["calls"], [])

    def test_json_output(self):
        image = make_image(self.root, "a.png")
        out = self.root / "alt.json"
        code = ab.main(
            [str(image), "--format", "json", "--out", str(out), "--host", self.host, "--quiet"]
        )
        self.assertEqual(code, 0)
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["alt"], "A red bicycle leans on a brick wall.")
        self.assertEqual(data[0]["tags"], ["bicycle", "wall", "red"])

    def test_sidecar_output(self):
        image = make_image(self.root, "a.png")
        code = ab.main(
            [str(image), "--format", "sidecar", "--host", self.host, "--quiet"]
        )
        self.assertEqual(code, 0)
        sidecar = self.root / "a.alt.txt"
        self.assertTrue(sidecar.exists())
        text = sidecar.read_text(encoding="utf-8")
        self.assertIn("A red bicycle leans on a brick wall.", text)
        self.assertIn("tags: bicycle, wall, red", text)

    def test_no_images_exits_two(self):
        code = ab.main([str(self.root / "empty"), "--host", self.host, "--quiet"])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
