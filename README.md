# alttext-batch

Write alt text and tags for a folder of images with a local vision model.
No account, no API key, no upload.

Alt text is the text a screen reader reads for an image. Most sites need it,
and most people write it by hand, one image at a time. This tool does the first
draft for a whole folder and writes it to a file you can check and import.

## Contents

- [The problem](#the-problem)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [Examples](#examples)
- [Options](#options)
- [How it works](#how-it-works)
- [Limits](#limits)
- [Troubleshooting](#troubleshooting)
- [Tests](#tests)
- [Project layout](#project-layout)
- [Licence](#licence)
- [Credits](#credits)

## The problem

A content team adds 200 photos. Each one needs alt text. A person opens each
file, looks at it, and writes a sentence. That is slow, and it is easy to skip.

A cloud service can do it, but that means an account, a key, a price, and your
images leaving the machine. This tool sends each image to a vision model that
runs on your own computer. Nothing leaves the laptop.

## Requirements

- Python 3.9 or newer. No packages to install.
- [Ollama](https://ollama.com) running on `127.0.0.1:11434`.
- A vision model, for example `qwen2.5vl:3b` (about 3 GB).

The tool does not download a model. It tells you the exact `ollama pull`
command when one is missing.

## Install

Three ways. Pick one.

**1. One file, no install.** Download and run it:

```bash
curl -fsSL https://raw.githubusercontent.com/Quantico-code/alttext-batch/main/alttext_batch.py -o alttext_batch.py
python3 alttext_batch.py photos/ --out alt.csv
```

**2. Clone the repo.** Use this if you want the tests and the examples:

```bash
git clone https://github.com/Quantico-code/alttext-batch
cd alttext-batch
python3 alttext_batch.py photos/ --out alt.csv
```

**3. Install as a command.** This puts `alttext-batch` on your PATH:

```bash
pipx install git+https://github.com/Quantico-code/alttext-batch
alttext-batch photos/ --out alt.csv
```

## Quick start

```bash
# 1. Get a local vision model (one time, about 3 GB)
ollama pull qwen2.5vl:3b

# 2. See what the tool will do, without calling the model
python3 alttext_batch.py photos/ --dry-run

# 3. Run it
python3 alttext_batch.py photos/ --out alt.csv

# 4. Read alt.csv, fix what is wrong, then import it
```

## Examples

**A folder, four images at a time:**

```bash
python3 alttext_batch.py photos/ --jobs 4 --out alt.csv
```

**Only the large photos, as JSON:**

```bash
python3 alttext_batch.py "photos/2026/*.jpg" --format json --out alt.json
```

**One text file next to each image:**

```bash
python3 alttext_batch.py photos/ --format sidecar
```

That writes `photos/bike.png` and `photos/bike.alt.txt`. The sidecar format is
useful when a CMS reads a text file next to the image.

**Continue a run that stopped:**

```bash
python3 alttext_batch.py photos/ --out alt.csv --resume
```

`--resume` reads a CSV output file and skips every path already in it. It works
with the default CSV format only, not with `--format json` or `sidecar`.

**A different model:**

```bash
ollama pull qwen2.5vl:7b
python3 alttext_batch.py photos/ --model qwen2.5vl:7b
```

**Your own prompt:**

```bash
python3 alttext_batch.py photos/ --prompt "Describe this image for a blind reader in one short sentence."
```

The built-in prompt asks for one sentence under 125 characters and up to six
tags. A custom prompt must still ask for the `ALT:` and `TAGS:` lines, or the
parser has nothing to read.

### Output

CSV, with a header row:

```
path,alt,tags
photos/bike.png,A red bicycle leans on a brick wall beside a closed blue door.,"bicycle, wall, door, street"
```

The tags field is quoted because it contains commas. That is correct CSV.

JSON:

```json
[
  {
    "path": "photos/bike.png",
    "alt": "A red bicycle leans on a brick wall beside a closed blue door.",
    "tags": ["bicycle", "wall", "door", "street"]
  }
]
```

## Options

| Flag | Default | Meaning |
|---|---|---|
| `inputs` | required | image files, folders or globs |
| `--out PATH` | `alt.csv` | output file |
| `--format csv\|json\|sidecar` | `csv` | output shape |
| `--prompt TEXT` | built in | replace the prompt |
| `--model NAME` | `qwen2.5vl:3b` | Ollama vision model |
| `--host URL` | `http://127.0.0.1:11434` | Ollama address |
| `--resume` | off | skip images already in the output |
| `--dry-run` | off | list the work, call nothing |
| `--max-kb N` | `4096` | skip images larger than this |
| `--jobs N` | `1` | parallel requests |
| `--timeout N` | `120` | seconds per image |
| `--quiet` | off | no per-image progress |

Exit codes: `0` success, `2` bad usage, missing Ollama, or missing model.

## How it works

1. `find_images` expands the inputs and keeps only known image extensions.
2. Each image is read as bytes and base64 encoded.
3. The bytes go to `POST /api/generate` on `127.0.0.1:11434` with the prompt and
   `stream: false`.
4. `parse_response` reads the `ALT:` and `TAGS:` lines. It tolerates extra
   prose, bold prefixes, and a missing `TAGS:` line.
5. `clean_alt` and `clean_tags` normalise the text: they drop "image of" and
   "a photo of", remove markdown, lowercase the tags, turn spaces in tags into
   hyphens, and cap the list at six.
6. The row is written and flushed before the next image starts, so a crash
   keeps the finished work.

Before the first request, the tool reads `/api/tags`. If Ollama is not running,
or the model is not pulled, it prints the exact `ollama pull` command and exits
with code 2. It never starts a download on its own.

## Limits

- A small vision model makes mistakes. Read the output before you publish it.
  This tool writes a first draft, not a final answer.
- Images are not resized, because that would need an extra package. Very large
  files are slow to encode. `--max-kb` (default 4096) skips them with a warning.
- Some vision models do not read GIF or TIFF well. Convert those first.
- Alt text quality depends on the model. A 3B model is fast; a 7B model is
  better. Change it with `--model`.
- The tool does not know your page. Alt text that repeats the caption is still
  wrong, even when the sentence is correct.

## Troubleshooting

**`Ollama is not running`** — start it with `ollama serve`, or open the Ollama
app. Then run the tool again.

**`model not found`** — the tool prints the pull command. Run it, for example
`ollama pull qwen2.5vl:3b`.

**It is slow.** One image at a time is the default. Add `--jobs 4`. A smaller
model is faster. `--max-kb 1024` skips the big files.

**The alt text is empty or odd.** Some models answer in a different shape. Try
another model, or a shorter `--prompt` that asks for `ALT:` and `TAGS:`.

**A file is skipped.** It is larger than `--max-kb`, or its extension is not in
the image list. Raise the limit, or convert the file.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

26 tests. No network, no model, no images on disk: the tests use a stub server.

## Project layout

```
alttext-batch/
  alttext_batch.py        the whole tool
  tests/test_alttext_batch.py
  README.md
  LICENSE
  pyproject.toml
```

## Licence

The No-Selling Licence v1.0. Copyright (c) 2026 Quanti. Founded by Lucas Owen.
Free to use, not free to sell. See `LICENSE`.
Commercial use needs a written licence and the credit terms in section 4.

## Credits

- [Ollama](https://ollama.com) (MIT) for the local model server.
- A vision model such as [Qwen2.5-VL](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct)
  (Apache-2.0). The tool does not ship or download a model.

This tool is not affiliated with Ollama or the Qwen project.
