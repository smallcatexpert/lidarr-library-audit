# Lidarr library audits for Docker

Use these scripts to review your library manually. They read Lidarr and MusicBrainz through GET requests and check local audio paths. They write an inventory, a metadata cache and reports. They never change music files, selections or monitoring, start searches or schedule jobs.

**Looking for deluxe and expanded editions?** Open `expanded_albums.csv` after running the first audit. For singles, EPs and compilations, start with `studio_releases.csv` after running both audits.

## Run on the Docker host

Use Python 3.9 or newer. All three scripts use only the Python standard library. Keep them together. In GitHub, choose **Code → Download ZIP**, extract it and open a terminal in the directory containing the scripts. Replace `/path/to/music` with the absolute music path on the host. Quote paths containing spaces.

### 1. Take a fresh inventory

```bash
python3 --version
python3 -B lidarr_snapshot.py --music "/path/to/music"
```

The exporter uses the Docker container named `lidarr`, reads its mounted `/config/config.xml`, and connects through the local HTTP port and URL base. It needs access to Docker, that file and the music share. It keeps the API key in memory. There is no key to paste. The exporter queries Lidarr API v1 status, artists, albums, track files and tracks. It checks the exact container name so a test container with “lidarr” in its image name won't conflict.

The exporter writes `~/lidarr-audit-data/lidarr_inventory.json.gz` by default. It can take a while because it checks every catalog album for files. If the exporter reports errors, review the **File reconciliation** section of the first audit before relying on the results. If you already have a snapshot, you can reuse it. Its contents stay fixed until you run the exporter again.

### 2. Choose one command

**Album editions only**

```bash
python3 -B lidarr_snapshot_audit.py
```

**Both audits**, including singles, EPs and compilations

```bash
python3 -B studio_coverage.py
```

The second command runs the first audit itself. You can skip the first command if you want both. Keep the terminal open. When asked, enter a real contact email or project URL for the MusicBrainz User-Agent. You can also set `MB_CONTACT` in the environment. MusicBrainz receives this identification and catalog IDs. Your file paths and Lidarr key stay local.

### 3. Find the reports

The default output directory is **`~/lidarr-audit-data`** in the current account’s home directory. Run all steps as the same user or specify the same `--out` directory each time. A new run replaces reports with the same names. The scripts create private files owned by the account running them, so network share access depends on your permissions. Keep all reports and snapshots outside Git. They can reveal artists, titles and NAS paths.

## How to read the first audit

Each row in **`expanded_albums.csv`** is one album. The largest extra counts appear first.

| Column | Meaning |
|---|---|
| Files on disk | Lidarr-linked audio files found in the directory scan |
| Original album tracks | Tracks on the chosen reference edition |
| Extra tracks on disk | Additional recording occurrences in your linked files |
| Extra track names | The extra titles, prefixed by medium and track number |
| Lidarr selected track count | How many tracks the selected edition expects, including missing files |
| Standard and selected edition links | Open both in MusicBrainz to compare track lists. A blank standard link means no matching alternative was verified in Lidarr. |

For example, **13 files, 12 original tracks and 1 extra** means one additional recording. The extra track names column identifies it. An album can have missing originals as well as extras, so subtraction alone can mislead.

- `lidarr_album_audit.md` gives the summary, incomplete selections, unlinked paths and findings by category.
- `lidarr_album_audit.csv` includes all imported albums. Filter `classification` for standalone box sets, compilations or uncertain matches. Read `reason` and `confidence` before drawing conclusions.
- `missing_original` lists original recordings missing from linked files. `missing_selected` lists unfilled positions on the selected edition, which can include a repeated disc. `selected_extras` includes extras even if you never downloaded them. `extra_on_disk` only counts extras present in linked files.
- `reference_id` identifies the MusicBrainz issue used for comparison. `recommended_id` and `alternatives` describe matching choices in the Lidarr snapshot. Release dates can differ from the album's first publication date.

## How to read the second audit

Start with **`studio_coverage.md`** for the totals. Check **`studio_releases.csv`** for an individual source. Compare `downloaded` with `selected` first. Coverage applies only to linked tracks found on disk.

| Coverage | Meaning |
|---|---|
| Already covered | Every downloaded track has a matching recording on a studio listing you hold |
| Full with additions | Every downloaded track has an exact match, but some require additional editions |
| Partial | Only some downloaded tracks have exact matches |
| No exact matches | No downloaded track has a verified standard match |

Open **`studio_tracks.csv`** for the evidence. “Obtainable” means a matching release is documented. The script does not check availability from stores or indexers. “Alternative version” means a shared musical work with a different recording ID. “No studio match” does not prove exclusivity. “Uncertain” includes ambiguous editions, missing lookups and similar titles without confirmed identity. **`studio_exceptions.csv`** explains why candidate groups were withheld.

**`studio_minimum.csv`** lists a minimum set of specific editions covering the additional exact matches among the accepted candidates. A row with `unique_recordings = 1` and `album_tracks = 14` means **one matching song on a 14-track album**. The same recording may appear on several rows. Filter `complete_source_set` to True for the subset contributing to sources that can be covered completely. `release_in_lidarr` indicates a catalog option. `group_in_library` indicates you have files for some edition of that album.

## Reruns, privacy and troubleshooting

- Run one audit at a time. A first pass can take hours. MusicBrainz requests are spaced at least 1.15 seconds apart with retries for temporary failures. Rerun the same audit command after an interruption. It rebuilds the reports and reuses completed lookups in `.lidarr_audit_cache` for 30 days. A stopped inventory export must restart from the beginning.
- Add `--offline` to either audit to use cached data only, including older entries. Missing cache entries can produce incomplete findings. A first run needs network access.
- The exporter requires `--music` on every run. Use `--container` to override `lidarr` and `--out` to change the output directory. For either audit you can give the snapshot path as the first argument and set `--out` and `--cache`. For example, from a directory containing the scripts and a copied snapshot, run `python3 -B studio_coverage.py lidarr_inventory.json.gz --out ./reports`. Docker is only needed for exporting.
- If many files appear absent, check the Docker volume mappings and music root before interpreting counts. A downloaded track without a valid Lidarr association may be absent from coverage.
- The scripts compare recording IDs and linked paths. They cannot verify audio fingerprints, mastering, library changes since export or missing MusicBrainz credits. The edition rules consider date, official status, region, format and track sequence. No collection-specific overrides are included. Review ambiguous original editions, box sets and archival collections manually. Duplicate screening is limited to repeated imported release groups. Neither audit justifies deleting a file on its own.
