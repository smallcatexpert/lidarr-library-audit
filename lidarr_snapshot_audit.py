import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error as err
import urllib.parse as url
import urllib.request as web
from collections import Counter, defaultdict
from pathlib import Path

os.umask(0o077)
env = os.environ.get


class Problem(Exception):
    pass


def save(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    with gzip.open(tmp, "wt", encoding="utf8") as out:
        json.dump(data, out, ensure_ascii=False)
    tmp.replace(path)


def read(path):
    with gzip.open(path, "rt", encoding="utf8") as f:
        return json.load(f)


last = 0


def mb(route, **params):
    global last
    uri = (
        "https://musicbrainz.org/ws/2/"
        + route
        + "?"
        + url.urlencode(dict(fmt="json", **params))
    )
    path = cache / (hashlib.sha256(uri.encode()).hexdigest() + ".gz")
    if path.exists() and (args.offline or time.time() - path.stat().st_mtime < 2592000):
        try:
            return read(path)
        except (ValueError, OSError, EOFError):
            pass
    if args.offline:
        raise Problem("MusicBrainz page unavailable offline")
    for n in range(4):
        time.sleep(max(0, last + 1.15 - time.monotonic()))
        last = time.monotonic()
        try:
            with web.urlopen(
                web.Request(
                    uri,
                    headers={"User-Agent": "LidarrLibraryAudit/1.0 (" + contact + ")"},
                ),
                timeout=60,
            ) as f:
                data = json.load(f)
            save(path, data)
            return data
        except (err.URLError, TimeoutError) as e:
            if n == 3 or getattr(e, "code", 503) not in (429, 500, 502, 503, 504):
                raise
            delay = getattr(e, "headers", {}).get("Retry-After", "0")
            time.sleep(max(3 * 2**n, int(delay) if delay.isdigit() else 10))


EXP = "Expanded studio album"
STD = "Standard studio album"
DUP = "Duplicate album release"
BOX = "Standalone box set"
UNC = "Uncertain — manual review required"
edition = re.compile(
    r"deluxe|expanded|bonus|anniversary|collector|box[ -]?set|special edition|limited edition|outtakes|extras|demos|plus tracks",
    re.I,
)


def desc(r):
    return " ".join(str(r.get(k) or "") for k in ("title", "disambiguation"))


def listing(r):
    result = []
    for m in r.get("media", []):
        tracks = m.get("tracks") or []
        if len(tracks) != m.get("track-count", len(tracks)) or not tracks:
            return []
        for t in ([m["pregap"]] if m.get("pregap") else []) + tracks:
            rec = t.get("recording") or {}
            result.append(
                (
                    rec.get("id"),
                    str(m["position"])
                    + "."
                    + str(t.get("number", "?"))
                    + " "
                    + str(t.get("title") or rec.get("title", "?")),
                    t.get("id"),
                )
            )
    return result


def sig(r):
    ids = tuple(t[0] for t in listing(r))
    return ids if all(ids) else ()


def date(r):
    return r.get("date") or ""


def pick(releases):
    pool = [
        r
        for r in releases
        if r.get("status") == "Official"
        and date(r)
        and not edition.search(desc(r))
        and not re.search("promo|sampler|test pressing|reissue|remaster", desc(r), re.I)
        and not any(
            re.search("DVD|VHS|video|Blu-ray", m.get("format") or "", re.I)
            for m in r.get("media", [])
        )
    ]
    if not pool:
        raise Problem("No dated official standard candidate")
    year = min(int(date(r)[:4]) for r in pool)
    early = [r for r in pool if int(date(r)[:4]) == year]
    if any(not sig(r) for r in early):
        raise Problem("Incomplete original-year track metadata")
    variants = defaultdict(list)
    for r in early:
        variants[sig(r)].append(r)

    def support(k):
        return len(
            set(
                (r.get("country"), tuple(m.get("format") for m in r["media"]))
                for r in variants[k]
            )
        )

    best = sorted(variants, key=support, reverse=True)
    if len(best) > 1 and support(best[0]) <= sum(map(support, best[1:])):
        raise Problem(
            "Conflicting original-year listings by region or format: "
            + " | ".join(str(r.get("country")) + " " + r["id"] for r in early)
        )
    matches = variants[best[0]]
    return min(matches, key=lambda r: (date(r), r["id"])), variants


def diff(left, right):
    remaining = Counter(t[0] for t in right)
    result = []
    for k, label, _ in left:
        if remaining[k]:
            remaining[k] -= 1
        else:
            result.append(label + " [" + str(k) + "]")
    return result


def join(xs):
    return " | ".join(map(str, xs))


def category(info):
    s = " ".join(info.get("secondary-types") or []).lower()
    primary = (info.get("primary-type") or "").lower()
    if re.search(r"box[ -]?set|boxed set", desc(info), re.I):
        return BOX
    if primary in ("ep", "single"):
        return "Single or EP"
    for key, label in [
        ("live", "Live album"),
        ("remix", "Remix album"),
        ("compilation", "Compilation or greatest hits"),
    ]:
        if key in s or (
            key == "compilation"
            and re.search("greatest hits|best of", desc(info), re.I)
        ):
            return label
    if primary != "album" or s:
        return UNC


def safe(e):
    return (
        str(e)
        if isinstance(e, Problem)
        else type(e).__name__ + " " + str(getattr(e, "code", ""))
    )


def run(data, out, offline):
    rows = []
    files = set(data["files"])
    assigned = set()
    dirs = defaultdict(set)
    albums = [
        a for a in data["albums"] if a.get("trackFiles") or a.get("reportedFiles")
    ]

    def host(f):
        p = Path(f["path"])
        for m in sorted(data["mounts"], key=lambda m: -len(m["destination"])):
            if p.is_relative_to(m["destination"]):
                return str(Path(m["source"]) / p.relative_to(m["destination"]))
        return str(p)

    for a in albums:
        for f in a.get("trackFiles", []):
            p = host(f)
            dirs[str(Path(p).parent)].add(a["id"])
            assigned.add(p)
    duplicates = Counter(a["foreignAlbumId"] for a in albums)

    def evaluate(a):
        g = a["foreignAlbumId"]
        artist = data["artists"][str(a["artistId"])]["artistName"]
        selected = [r for r in a["releases"] if r["monitored"]]
        r = selected[0] if len(selected) == 1 else {}
        rid = r.get("foreignReleaseId")
        paths = {f["id"]: host(f) for f in a.get("trackFiles", [])}
        folders = sorted(set(str(Path(p).parent) for p in paths.values()))
        tracks = sorted(
            a.get("tracks", []),
            key=lambda t: (t["mediumNumber"], t["absoluteTrackNumber"]),
        )

        def tr(t):
            return (
                t["foreignRecordingId"],
                str(t["mediumNumber"]) + "." + str(t["trackNumber"]) + " " + t["title"],
                t["foreignTrackId"],
            )

        ct = list(map(tr, tracks))
        disk = [tr(t) for t in tracks if paths.get(t["trackFileId"]) in files]
        notes = []
        if len(folders) > 1:
            notes.append("Linked files split across folders")
        if any(len(dirs[p]) > 1 for p in folders):
            notes.append("Shared folder with another Lidarr album")
        if set(paths.values()) - files:
            notes.append("Missing mapped paths")
        if len(disk) != len(ct):
            notes.append("Incomplete selection on disk")
        if len(disk) != len(paths):
            notes.append("File and recording links differ")
        row = dict(
            artist=artist,
            album=a["title"],
            lidarr_id=a["id"],
            release_group=g,
            current_id=rid,
            recommended_id="",
            current_date="",
            original_date="",
            current_tracks=r.get("trackCount"),
            actual_files=len(set(paths.values()) & files),
            original_tracks="",
            excess_tracks="",
            current_discs=r.get("mediumCount"),
            original_discs="",
            additional_discs="",
            directory=join(folders),
            classification=UNC,
            reason="",
            action="Review manually",
            confidence="Low",
            links="",
            reference_id="",
            alternatives="",
            selected_extras="",
            extra_on_disk="",
            missing_original="",
            missing_selected=join(diff(ct, disk)),
            selection=labeled(r),
            group_date=(a["releaseDate"] or "")[:10],
            metadata="",
            original_listing="",
            current_listing=join(t[1] for t in ct),
        )
        info = {
            "primary-type": a["albumType"],
            "secondary-types": a["secondaryTypes"],
            "title": a["title"],
            "disambiguation": a["disambiguation"],
        }
        cat = category(info)
        if cat:
            row.update(
                classification=cat,
                reason="Lidarr group type or collection title",
                confidence="Medium" if cat != UNC else "Low",
                action="Review separately",
            )
        try:
            if not g:
                raise Problem("Missing release group ID")
            if not rid:
                raise Problem("No unique selection")
            rs = {}
            while True:
                page = mb(
                    "release",
                    **{
                        "release-group": g,
                        "inc": "recordings+media",
                        "limit": 50,
                        "offset": len(rs),
                    },
                )
                before = len(rs)
                rs.update((x["id"], x) for x in page["releases"])
                if len(rs) >= page["release-count"]:
                    break
                if len(rs) == before:
                    raise Problem("Pagination incomplete")
            row["metadata"] = str(len(rs)) + " MusicBrainz releases"
            if rid in rs:
                if rs[rid].get("packaging") == "Box":
                    notes.append("Selected release has box packaging")
                row["current_date"] = date(rs[rid])
                if sig(rs[rid]) != tuple(t[0] for t in ct):
                    notes.append("Selection differs from live MusicBrainz sequence")
            else:
                notes.append("Selected ID unavailable in live group")
            if not cat:
                try:
                    orig, variants = pick(rs.values())
                except Problem as exc:
                    if not str(exc).startswith("Conflicting"):
                        raise
                    early = [x for x in rs.values() if x["id"] in str(exc)]
                    seq = tuple(t[0] for t in ct)
                    matched = [x for x in early if sig(x) == seq]
                    if not matched or len(set(len(sig(x)) for x in early)) != 1:
                        raise
                    orig = min(matched, key=date)
                    variants = defaultdict(list)
                    for x in early:
                        variants[sig(x)].append(x)
                    notes.append(
                        "Exact original-year variant among equal-length sequences"
                    )
                ot = listing(orig)
                if (
                    row["group_date"]
                    and int(date(orig)[:4]) > int(row["group_date"][:4]) + 1
                ):
                    raise Problem("Reference postdates group by over one year")
                seq = tuple(t[0] for t in ct)
                candidates = [
                    x
                    for x in rs.values()
                    if sig(x) == seq
                    and x.get("status") == "Official"
                    and date(x)[:4] == date(orig)[:4]
                    and not edition.search(desc(x))
                ]
                if (
                    candidates
                    and seq in variants
                    and seq != sig(orig)
                    and len(seq) == len(sig(orig))
                ):
                    orig = min(candidates, key=date)
                    ot = listing(orig)
                    notes.append("Original-year regional or format variant")
                alt = [
                    x["id"]
                    for x in sorted(rs.values(), key=lambda x: (x != orig, date(x)))
                    if x["id"] in {b["foreignReleaseId"] for b in a["releases"]} - {rid}
                    and x.get("status") == "Official"
                    and sig(x) == sig(orig)
                ]
                extra = diff(ct, ot)
                missing = diff(ot, ct)
                actual = diff(disk, ot)
                row.update(
                    reference_id=orig["id"],
                    original_date=date(orig),
                    original_tracks=len(ot),
                    original_discs=len(orig["media"]),
                    additional_discs=max(0, r["mediumCount"] - len(orig["media"])),
                    original_listing=join(t[1] for t in ot),
                    alternatives=join(alt),
                    selected_extras=join(extra),
                    extra_on_disk=join(actual),
                    missing_original=join(diff(ot, disk)),
                )
                row["metadata"] += (
                    " · reference "
                    + str(orig.get("country"))
                    + " "
                    + join(m.get("format") for m in orig["media"])
                    + " · "
                    + str(len(variants))
                    + " original-year sequence(s)"
                )
                if seq == sig(orig) and rid in rs and sig(rs[rid]) != seq:
                    raise Problem("Verify changed MusicBrainz sequence")
                if seq == sig(orig):
                    row.update(
                        classification=STD,
                        reason="Ordered recording IDs match reference",
                        excess_tracks=0,
                        confidence="High",
                        action="No action",
                    )
                elif missing:
                    raise Problem(
                        "Different or missing recordings relative to reference"
                    )
                elif extra and (
                    edition.search(desc(r))
                    or re.search(
                        r"\b(live|demo|remix|interview|alternate take|outtake|acoustic|instrumental|bonus)\b",
                        join(extra),
                        re.I,
                    )
                    or (
                        row["current_date"][:4] > date(orig)[:4]
                        and rs[rid].get("country")
                        and any(
                            x.get("country") == rs[rid]["country"]
                            for x in variants[sig(orig)]
                        )
                    )
                ):
                    row.update(
                        classification=EXP,
                        reason="Selection contains all original recordings and additional tracks",
                        excess_tracks=len(actual),
                        recommended_id=alt[0] if alt else "",
                        confidence="High"
                        if len(variants) == 1 and len(variants[sig(orig)]) > 1
                        else "Medium",
                        action="Review track differences",
                    )
                else:
                    raise Problem("Sequence or possible regional difference")
        except Exception as e:
            msg = safe(e)
            if not row["metadata"]:
                row["metadata"] = msg
            if not cat:
                row["reason"] = msg
                if edition.search(desc(r)):
                    notes.append("Edition marker in selected release")
        if row["classification"] == EXP and row["excess_tracks"] == 0:
            notes.append("No additional recordings actually present")
            row.update(classification=UNC, recommended_id="", confidence="Medium")
        if (
            row["classification"] == EXP
            and seq in variants
            and not edition.search(desc(r))
            and not re.search(
                r"\b(live|demo|alternate take|outtake|remix|bonus)\b",
                row["extra_on_disk"],
                re.I,
            )
        ):
            notes.append("Original-year edition may be a regional variation")
            row.update(classification=UNC, recommended_id="", confidence="Low")
        if duplicates[g] > 1:
            row["classification"] = DUP
            notes.append("Repeated imported group")
        if notes:
            row["reason"] = join([row["reason"]] + notes)
            row["action"] = "Review manually"
            if row["confidence"] == "High":
                row["confidence"] = "Medium"
            if (
                row["classification"] == STD
                and not row["missing_selected"]
                and all(
                    "original" in n.lower() or "variant" in n.lower() for n in notes
                )
            ):
                row["action"] = "No action"
        if row["classification"] == STD and row["missing_selected"]:
            row.update(classification=UNC, confidence="Low")
        row["current_date"] = row["current_date"] or "Undated or unavailable"
        row["links"] = (
            "https://musicbrainz.org/release-group/"
            + str(g)
            + " "
            + " ".join(
                "https://musicbrainz.org/release/" + x
                for x in dict.fromkeys(
                    [rid, row["reference_id"], row["recommended_id"]]
                )
                if x
            )
        )
        return row

    if not albums:
        sys.exit("No imported albums in snapshot. Check the exporter.")
    for i, a in enumerate(albums, 1):
        if i % 50 == 1:
            print("Album", i, "of", len(albums), flush=True)
        rows.append(evaluate(a))
    write(rows, out, data, files - assigned, assigned - files)
    return rows, host


def labeled(r):
    return join(
        [
            r.get("title", ""),
            r.get("disambiguation", ""),
            r.get("format", ""),
            ", ".join(r.get("country") or []),
        ]
    )


def write(rows, out, data, stray, absent):
    rows.sort(
        key=lambda r: (
            r["classification"] != EXP,
            r["classification"],
            -int(r["excess_tracks"] or 0),
            r["artist"].casefold(),
            r["album"],
        )
    )
    counts = Counter(r["classification"] for r in rows)
    expanded = [r for r in rows if r["classification"] == EXP]
    summary = f"""# Lidarr album audit

Snapshot {data["date"]} · Lidarr {data["version"]}

| Measure | Count |
|---|---:|
| Imported albums examined | {len(rows):,} |
| Expanded selections | {len(expanded)} |
| Excess tracks present on expanded selections | {sum(r["excess_tracks"] for r in expanded)} |
| Potential duplicate records | {counts[DUP]} |
| Standalone box sets identified | {counts[BOX]} |
| Uncertain | {counts[UNC]} |
| Incomplete selections | {sum(bool(r["missing_selected"]) for r in rows)} |
| MusicBrainz groups fully retrieved | {sum(" MusicBrainz releases" in r["metadata"] for r in rows)} |
| Audio paths scanned | {len(data["files"]):,} |
| Unlinked audio paths | {len(stray)} |
| Missing mapped paths | {len(absent)} |
| Catalog records skipped without imports | {len(data["albums"]) - len(rows):,} |
| Snapshot errors | {len(data["errors"])} |

## Reading the findings

Excess totals count additional recording occurrences linked to files on disk for expanded selections only. An incomplete selection can omit original tracks. See the CSV for every ordered listing, track difference, alternative and recording ID in the differences. A blank means unavailable or inapplicable. Group dates come from Lidarr and may have default month or day values.

The reference uses dated official issues without promotional, video or special-edition markers. Original-year sequences are weighted by distinct country and format combinations. Where original issues of the same length vary, an exact original-year sequence can qualify. Other unresolved splits go to review. A reference date is the date of that particular issue. Alternatives require the same ordered MusicBrainz recording IDs and a release present in Lidarr. Media count changes alone do not imply expansion.

Disk checks use the exported paths and Lidarr track associations. They cannot verify embedded tags, audio identity, or unlinked copies. Duplicate screening checks repeated imported group IDs. A shared folder or split folder alone is insufficient. Standalone categories use Lidarr group types and title evidence. Review all candidates before making changes.

## Expanded albums by excess tracks on disk

| Artist | Album | Selected | Files | Original | Extra | Confidence |
|---|---|---:|---:|---:|---:|---|
{chr(10).join("| " + " | ".join(str(r[k]).replace("|", "/") for k in ("artist", "album", "current_tracks", "actual_files", "original_tracks", "excess_tracks", "confidence")) + " |" for r in expanded)}

## File reconciliation
"""
    stem = out / "lidarr_album_audit"

    def cell(v):
        s = "" if v is None else str(v)
        return "'" + s if s.lstrip().startswith(("=", "+", "-", "@")) else s

    with stem.with_suffix(".csv.part").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        for r in rows:
            w.writerow({k: cell(v) for k, v in r.items()})
    with (out / "expanded_albums.csv.part").open(
        "w", newline="", encoding="utf-8-sig"
    ) as f:
        w = csv.writer(f)
        w.writerow(
            [
                "Artist",
                "Album",
                "Files on disk",
                "Original album tracks",
                "Extra tracks on disk",
                "Extra track names (disc.track)",
                "Confidence",
                "Lidarr selected track count",
                "Current edition",
                "Standard edition in MusicBrainz",
                "Selected edition in MusicBrainz",
            ]
        )
        for r in expanded:
            w.writerow(
                [
                    cell(v)
                    for v in [
                        r["artist"],
                        r["album"],
                        r["actual_files"],
                        r["original_tracks"],
                        r["excess_tracks"],
                        re.sub(r" \[[0-9a-f-]{36}\]", "", r["extra_on_disk"]),
                        r["confidence"],
                        r["current_tracks"],
                        r["selection"],
                        ("https://musicbrainz.org/release/" + r["recommended_id"])
                        if r["recommended_id"]
                        else "",
                        "https://musicbrainz.org/release/" + r["current_id"],
                    ]
                ]
            )
    (out / "expanded_albums.csv.part").replace(out / "expanded_albums.csv")
    with stem.with_suffix(".md.part").open("w", encoding="utf8") as f:
        print(summary, file=f)
        for x in data["errors"]:
            print("-", x, file=f)
        for p in sorted(stray):
            print("- Unlinked", p, file=f)
        for p in sorted(absent):
            print("- Absent", p, file=f)
        for r in rows:
            if "Shared folder" in r["reason"] or "split across" in r["reason"]:
                print("-", r["artist"], r["album"], r["directory"], r["reason"], file=f)
        print("\n## Incomplete selections\n", file=f)
        for r in rows:
            if r["missing_selected"]:
                print(
                    f"- {r['artist']} — {r['album']} · {r['actual_files']} of {r['current_tracks']} files",
                    file=f,
                )
        prev = None
        for r in rows:
            cat = r["classification"]
            if cat != prev:
                print(f"\n## {cat} ({counts[cat]})\n", file=f)
            prev = cat
            print(f"### {r['artist']} — {r['album']} · #{r['lidarr_id']}\n", file=f)
            print(
                f"{r['actual_files']} files · {r['current_tracks']} tracks on {r['current_discs']} media · {r['confidence']} confidence\n",
                file=f,
            )
            for k in (
                "reason",
                "action",
                "selection",
                "directory",
                "current_date",
                "original_date",
                "original_tracks",
                "original_discs",
                "excess_tracks",
                "additional_discs",
                "metadata",
                "links",
                "recommended_id",
                "alternatives",
                "missing_original",
                "extra_on_disk",
                "missing_selected",
            ):
                if r[k] != "":
                    print("-", k.replace("_", " ").capitalize(), "—", r[k], file=f)
            print(file=f)
    for ext in (".csv", ".md"):
        stem.with_suffix(ext + ".part").replace(stem.with_suffix(ext))
    print(summary.split("## Reading")[0])


def setup():
    global args, cache, contact
    p = argparse.ArgumentParser(
        description="Audit a lidarr_snapshot.py export. Rerun to resume from cached MusicBrainz pages."
    )
    p.add_argument(
        "inventory",
        type=Path,
        nargs="?",
        default=None,
    )
    p.add_argument("--out", type=Path, default=Path.home() / "lidarr-audit-data")
    p.add_argument("--cache", type=Path)
    p.add_argument("--offline", action="store_true")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.inventory is None:
        args.inventory = args.out / "lidarr_inventory.json.gz"
    cache = args.cache or args.out / ".lidarr_audit_cache"
    cache.mkdir(parents=True, exist_ok=True)
    contact = env("MB_CONTACT", "")
    if not args.offline and not contact:
        contact = input("Contact email or URL for MusicBrainz: ").strip()
    if not args.offline and not ("@" in contact or contact.startswith("https://")):
        sys.exit("Set MB_CONTACT to your contact email or URL")
    if not args.inventory.is_file():
        sys.exit("Missing inventory. Run lidarr_snapshot.py or supply a snapshot path.")
    return args, read(args.inventory)


if __name__ == "__main__":
    options, snapshot = setup()
    run(snapshot, options.out, options.offline)
