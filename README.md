# Memory Lane CLI

Memory Lane CLI is a Python tool designed to help groups organize and relive shared photo collections. It automatically sorts, renames, and clusters images based on metadata, making it easy to manage large sets of photos from trips or events. The project aims to support advanced features like duplicate detection, timeline and map generation, and collaborative photo filtering, with future plans for exporting to print-ready formats.

## Installation

Install `memory-lane` as a standalone tool with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install .
```

After installation, commands are grouped by feature under `memory-lane`:

```bash
memory-lane organize parse    # write an audit CSV
memory-lane organize resolve  # choose a date where it is uncertain
memory-lane organize move     # rename files according to the CSV
memory-lane organize undo     # put moved files back
memory-lane organize inspect  # show where the date of one file comes from
```

### Shell autocompletion

Generate tab-completion for commands, subcommands, flags, and option choices:

```bash
# Zsh (add to ~/.zshrc)
eval "$(memory-lane completion zsh)"

# Bash (add to ~/.bashrc)
eval "$(memory-lane completion bash)"
```

## Project Structure

The codebase separates shared media primitives from self-contained feature packages:

```text
src/memory_lane/
├── cli.py          # Root CLI mounting each feature's subcommand group
├── completion.py   # Bash and zsh completion generator introspecting the CLI parser
├── constants.py    # Shared extensions, formats, and column names
├── core/           # Shared media/metadata primitives (EXIF, video, GPS, hashing, naming, formats)
└── organize/       # Feature package: audit CSV, date resolution, safe moving, undo, inspection
```

New capabilities (such as map generation, image resizing, or book export) can be added as isolated peer packages alongside `organize/`, reusing `core/` and registering their own subcommand group in `cli.py`.

### Development setup

```bash
uv venv
uv pip install -e ".[dev,test]"
uv run pre-commit install
```

Run the tests with:

```bash
uv run pytest
```

## Supported File Formats

Memory Lane CLI currently supports the following popular file formats:

- **Images:** JPG, JPEG, PNG, HEIC, BMP
- **Videos:** MOV, MP4, WMV

Support for additional formats may be added in the future. But probably not.

## Google Photos / Google Takeout support

Memory Lane can read the side-car JSON files that come with a Google Photos
Takeout export (``*.supplemental-metadata.json``, including shortened and
numbered names). If a photo or video does not
have a usable embedded date, the capture date is read from the JSON metadata and
used for the ``YYYY-MM-DD-HHMM-SS`` filename mapping. GPS coordinates are read
from the same JSON (``geoData`` / ``geoDataExif``) or from embedded EXIF when
available.

The tool is designed to be Unix-friendly. Feed it a list of files from ``find``
and it emits an audit CSV:

```bash
find /path/to/dump -type f | memory-lane organize parse -o audit.csv 2>audit.log
```

If you see a weird date (like a ``1946`` video) and want to know where it came
from, inspect a single file:

```bash
memory-lane organize inspect /path/to/VID_20120323_165044.mp4
memory-lane organize inspect /path/to/photo.jpg --json
```

The audit CSV contains one row per supported file with detected dates,
authors, GPS coordinates, a proposed ``best_name``, and a ``warnings`` column
that flags missing or uncertain metadata:

| Warning | Meaning |
|---|---|
| ``no_date`` | No date found, so the file is named ``nodate_`` and its old name |
| ``upload_date`` | Only the upload time is known, not when it was taken |
| ``utc_time`` | The time is UTC, so it can be hours off from local time |
| ``maybe_resaved`` | From a chat or other app, so the date may be when it was saved |
| ``no_author`` | No camera model found |
| ``no_gps`` | No coordinates found |
| ``google_variant`` | Edited copy or effect made by Google Photos |

Files with something in the ``errors`` column are not moved:

| Error | Meaning |
|---|---|
| ``date_conflict`` | The date sources disagree by more than a day |
| ``suspicious_date`` | The camera clock was probably not set, like a date in 1970 |
| ``parse_failed`` | The file could not be read |
| ``name_conflict`` | Different files map to the same ``best_name`` |

``parse`` ends with a count of each. They are defined in ``src/memory_lane/organize/tags.py``.

``author`` is a hash of the camera's make and model, plus its serial number or
owner name if it has one. Phones have neither, so two phones of the same model get
the same ``author``.

Unsupported file types are not in the CSV, but ``parse`` logs how many there were.

### Date validation and conflicts

Dates can come from: embedded metadata, Takeout JSON
``photoTakenTime``, Takeout JSON ``creationTime``, the filename itself, or the
picture of a Live Photo.
``parse`` also writes every discovered date into a ``date_sources`` column
(for example
``embedded=2012-03-23T15:51:15;json_photo=2012-03-23T15:50:44;filename=2012-03-23T16:50:44``).

For photos the embedded date is EXIF ``DateTimeOriginal``, when the picture was
taken, rather than ``DateTime``, which editing software updates. ``creationTime``
is the upload time, so it is only used if there is nothing else, and it never
counts as consensus or conflict.

EXIF dates are local time, but Takeout and video dates are UTC. If the filename has
the same moment in local time, as in ``VID_20141124_164718.mp4``, that is used.
Otherwise the file is named after the UTC time, which can be some hours off, and
close to midnight a day. These get the ``utc_time`` warning.

iPhones also store the local time in a video. That is the ``embedded_local`` date. It
replaces the normal date of the video, which becomes the time of export when the
video is shared.

Files from chat apps such as WhatsApp have often lost their date, or have the time at
which they were saved. There is no way to know, so the best date available is used,
with the ``maybe_resaved`` warning. Correct them with ``resolve --file`` if you know better.

Dates like ``03-08-2024`` in filenames are read with the day first, unless that is
impossible, as in ``08-24-2024``. If a folder has American dates, use
``parse --month-first``. ``parse`` tells you if it finds such names.

Files without any date are named after their old name, like
``nodate_group_9_jimmy-42255.png`` for ``group_9 jimmy.png``. Spaces and other characters
that need escaping in a shell are replaced by ``_``.

The video of a Live Photo (``IMG_1.HEIC`` + ``IMG_1.MOV``) takes its date from the
picture, so that they sort together. This is the ``companion`` date. It also takes the
author, and GPS if it has none. To count as a Live Photo, the video must be in the
same folder, at most 5 seconds long, and not have a date that contradicts the picture.

When multiple sources exist, ``parse`` looks for **consensus** (two or more
sources that agree within a day). Old dates are not thrown away, as they can be
genuine for scanned photos.

Some phones wrote video dates that are read as exactly 66 years too early, such as
``1946`` for 2012. These are corrected if the Takeout JSON or filename confirms it.

Obvious epoch-zero sentinels (``1904-01-01`` from an unset QuickTime clock,
``1970-01-01`` from an unset Unix clock) are ignored, but any other old date
is kept. If two or more sources disagree by more than one day, a
``date_conflict`` **error** is added (separate ``errors`` column) so a human
can pick the right date before running ``move``.

### Settling conflicts

The workflow is ``parse`` → ``resolve`` → ``move``. ``resolve`` asks about every
conflicting or suspicious date and saves each answer in the CSV, so you can stop and continue later:

```bash
memory-lane organize resolve audit.csv
```

You can also settle them without questions:

```bash
# One file. This also works to correct a date that has no conflict.
memory-lane organize resolve audit.csv --file 20160703_095609.mp4 --use filename
memory-lane organize resolve audit.csv --file scan_004.jpg --date 1987-06-15

# All in the same way. Suspicious dates are never chosen like this.
memory-lane organize resolve audit.csv --all --use json_photo
```

For a ``suspicious_date`` the upload time is suggested. It is not when the photo was
taken, but with automatic upload it is usually close, and always later.

``resolve`` only changes the CSV, never a photo. A date you type is recorded as ``manual`` in
``date_sources``. As the CSV now holds your decisions, ``parse`` does not replace an
existing file unless you add ``--force``.

``move`` leaves files with an error where they are, so you can also settle them
afterwards and run the same ``move`` again. Use ``--allow-errors`` to accept all
suggested names as they are.

### Google Photos variants

Because Google Photos Takeout often exports both originals *and* Google-made
variants (``foo.jpg``, ``foo-edited.jpg``, ``foo-EFFECTS.jpg``,
``foo-MOTION.gif``), every row gets an ``origin`` column:

- ``original`` – the untouched file
- ``edited`` / ``effects`` / ``motion`` / ``animation`` – a Google Photos variant

Google variants are also flagged in the ``warnings`` column as
``google_variant``.

You can review or edit the CSV before renaming:

```bash
# Flat output directory
memory-lane organize move audit.csv /path/to/sorted --dry-run
memory-lane organize move audit.csv /path/to/sorted

# Or organize into year-month subfolders (e.g. sorted/2024-01/...)
memory-lane organize move audit.csv /path/to/sorted --by-year-month

# Skip Google Photos variants entirely during the move
memory-lane organize move audit.csv /path/to/sorted --skip-warnings google_variant
```

### Safety

- The whole CSV is checked first. If two different photos would get the same
  name, or a file is already there, nothing is moved. ``--dry-run`` does the same check.
- Existing files are never overwritten.
- Exact duplicates are left where they are, also if they have another name or extension.
- It ends with a list of the files that were not moved, and why.
- Moving to another disk copies the file and verifies it before removing the source.
- The exit code is 1 if anything failed.

Every run writes an undo log to the target folder:

```bash
memory-lane organize undo /path/to/sorted/memory-lane-undo-20240120-125642-000000.jsonl
```

Side-car JSON files are not moved; they are yours to keep or remove.

``parse`` checks every file path individually for its side-car JSON, so you can
mix Takeout files with normal files and use ``find`` exactly the way you want.
``move`` ignores the original folder structure and writes files straight into
the target directory; grouping by date/location will come in a later version.

## MVP

- From a folder full of images, find all images which are the same (no matter the name of the file)
- Rename images to YYYY-MM-DD-HHMM-SS-Author.png, using pillow and metadata of the image
    - Get all unique camera, so authors can be added
    - Add some unique name (minified hash?) so there is no overwrites
- Remove whatsapp photos:
    - Do photo lose their metadata?
    - Do photo lose enough resolution to not compare?
- What if no metadata found?

## TODO

- More file types: GIF, WebP, RAW, AVI, 3GP
- Based photo filtering (based on human choice, location and time)
- Meta-data time-line and GPS location usage, for GPX-like map route generation
- Latex book export for easy printing service
- Web interface, based on the folder. Store changes in .sqlite database
