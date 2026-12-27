# Memory Lane CLI

Memory Lane CLI is a Python tool designed to help groups organize and relive shared photo collections. It automatically sorts, renames, and clusters images based on metadata, making it easy to manage large sets of photos from trips or events. The project aims to support advanced features like duplicate detection, timeline and map generation, and collaborative photo filtering, with future plans for exporting to print-ready formats.

## Installation

Install `memory-lane` as a standalone tool with [uv](https://docs.astral.sh/uv/):

```bash
uv tool install .
```

After installation two commands are available globally:

```bash
memory-lane parse
memory-lane move
```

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

- **Images:** JPG, JPEG, PNG
- **Videos:** MOV, MP4

Support for additional formats may be added in the future. But probably not.

## Google Photos / Google Takeout support

Memory Lane can read the side-car JSON files that come with a Google Photos
Takeout export (``*.supplemental-metadata.json``). If a photo or video does not
have a usable embedded date, the capture date is read from the JSON metadata and
used for the ``YYYY-MM-DD-HHMM-SS`` filename mapping. GPS coordinates are read
from the same JSON (``geoData`` / ``geoDataExif``) or from embedded EXIF when
available.

The tool is designed to be Unix-friendly. Feed it a list of files from ``find``
and it emits an audit CSV:

```bash
find /path/to/dump -type f | memory-lane parse -o audit.csv 2>audit.log
```

If you see a weird date (like a ``1946`` video) and want to know where it came
from, inspect a single file:

```bash
memory-lane inspect /path/to/VID_20120323_165044.mp4
memory-lane inspect /path/to/photo.jpg --json
```

The audit CSV contains one row per supported file with detected dates,
authors, GPS coordinates, a proposed ``best_name``, and a ``warnings`` column
that flags missing metadata (``no_date``, ``no_author``, ``no_gps``).

### Date validation and conflicts

Dates can come from four places: embedded metadata, Takeout JSON
``photoTakenTime``, Takeout JSON ``creationTime``, or the filename itself.
``parse`` also writes every discovered date into a ``date_sources`` column
(for example
``embedded=1946-03-23T15:51:15;json_photo=2012-03-23T15:50:44;filename=2012-03-23T16:50:44``).

When multiple sources exist, ``parse`` looks for **consensus** (two or more
sources that agree within a day). This fixes common container-metadata epoch
bugs, like a QuickTime creation date misread as ``1946``, without throwing
away genuine historical dates from scanned photos.

Obvious epoch-zero sentinels (``1904-01-01`` from an unset QuickTime clock,
``1970-01-01`` from an unset Unix clock) are ignored, but any other old date
is kept. If two or more sources disagree by more than one day, a
``date_conflict`` **error** is added (separate ``errors`` column) so a human
can pick the right date before running ``move``.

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
memory-lane move audit.csv /path/to/sorted --dry-run
memory-lane move audit.csv /path/to/sorted

# Or organize into year-month subfolders (e.g. sorted/2024-01/...)
memory-lane move audit.csv /path/to/sorted --by-year-month

# Skip Google Photos variants entirely during the move
memory-lane move audit.csv /path/to/sorted --skip-warnings google_variant
```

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

- Based photo filtering (based on human choice, location and time)
- Meta-data time-line and GPS location usage, for GPX-like map route generation
- Latex book export for easy printing service
- Web interface, based on the folder. Store changes in .sqlite database
