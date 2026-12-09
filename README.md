# alttext-batch

Write alt text and tags for a folder of images with a local vision model. No
account, no API key, no upload.

## Quick start

```bash
# 1. Get a local vision model (one time, about 3 GB)
ollama pull qwen2.5vl:3b

# 2. Run the tool on a folder
python3 alttext_batch.py photos/ --out alt.csv

# 3. Check the result, then import alt.csv into your CMS or spreadsheet
```

No install step is needed. The tool is one file and uses only the Python
standard library. Python 3.9 or newer.

## What it does

- Walks folders, accepts globs, and de-duplicates by real path.
- Sends each image to a local vision model through Ollama.
- Asks for one alt sentence under 125 characters and up to 6 tags.
- Cleans the answer: drops "image of" and "a photo of", removes markdown,
  lowercases tags, turns spaces in tags into hyphens, and caps the list at 6.
- Writes CSV, JSON, or one `.alt.txt` file next to each image.
- Writes each row as it finishes, so a crash keeps the finished work.
- `--resume` skips images already in the output file.
- `--dry-run` shows the prompt and the file list, and calls nothing.
- `--jobs N` sends N requests at the same time.

## Example

This row comes from a run against a stub model, not a real photo. The parser and
the CSV writer are real; the description is the stub's fixed answer. The path is
shortened here.

```
path,alt,tags
photos/bike.png,A red bicycle leans on a brick wall beside a closed blue door.,"bicycle, wall, door, street"
```

The tags field is quoted because it contains commas. That is correct CSV.

## Built on

- [Ollama](https://ollama.com) (MIT) for the local model server.
- A vision model such as [Qwen2.5-VL](https://huggingface.co/Qwen/Qwen2.5-VL-3B-Instruct)
  (Apache-2.0). The tool does not ship or download a model.

## How it works

1. `find_images` expands the inputs and keeps only known image extensions.
2. Each image is read as bytes and base64 encoded.
3. The bytes go to `POST /api/generate` on `127.0.0.1:11434` with the prompt and
   `stream: false`.
4. `parse_response` reads the `ALT:` and `TAGS:` lines. It tolerates extra prose,
   bold prefixes, and a missing `TAGS:` line.
5. `clean_alt` and `clean_tags` normalise the text.
6. The row is written and flushed before the next image starts.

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

## Licence

The No-Selling Licence v1.0. Copyright (c) 2026 Quanti. Free to use, not
free to sell. See `LICENSE`.
Commercial use needs a written licence and the credit terms in section 4.

Ollama is MIT. Qwen2.5-VL is Apache-2.0. This tool is not affiliated with
either project.
