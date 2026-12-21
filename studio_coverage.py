"""Compare singles, EPs and compilations with studio releases. Run as a script."""

import csv
import functools
import re
import time
import unicodedata
from collections import Counter, defaultdict

import lidarr_snapshot_audit as audit
from lidarr_snapshot_audit import mb, read, save

if __name__ != "__main__":
    raise ImportError("Run studio_coverage.py as a script")
args, D = audit.setup()
out = args.out
first, host = audit.run(D, out, args.offline)
base = audit.cache / "cross"
base.mkdir(exist_ok=True)
A = {a["id"]: a for a in D["albums"]}
L = {a["foreignAlbumId"]: a for a in D["albums"]}
R = {r["release_group"]: r for r in first}
files = set(D["files"])


def linked(a):
    ids = {f["id"] for f in a.get("trackFiles", []) if host(f) in files}
    return [t for t in a.get("tracks", []) if t["trackFileId"] in ids]


# Limit existing coverage to standard recordings that survive an edition change.
present = defaultdict(set)
rows = []
errors = []
for r in first:
    a = A[r["lidarr_id"]]
    kind = r["classification"]
    if kind in [audit.STD, audit.EXP] and not r["missing_original"]:
        extras = Counter(re.findall(r"\[([0-9a-f-]{36})\]", r["extra_on_disk"]))
        for t in linked(a):
            k = t["foreignRecordingId"]
            if extras[k]:
                extras[k] -= 1
            elif k:
                present[k].add(r["artist"] + " — " + r["album"])
for r in first:
    if r["classification"] not in ["Single or EP", "Compilation or greatest hits"]:
        continue
    a = A[r["lidarr_id"]]
    source = linked(a)
    if len(source) != r["actual_files"]:
        errors.append("Check missing track links for Lidarr album " + str(a["id"]))
    for t in source:
        k = t.get("foreignRecordingId") or ""
        if not re.fullmatch("[a-f0-9-]{36}", k):
            k = ""
        rows.append(
            dict(
                type="Compilation"
                if r["classification"].startswith("Compilation")
                else a["albumType"],
                artist=r["artist"],
                release=r["album"],
                lidarr_id=a["id"],
                title=t["title"],
                recording="https://musicbrainz.org/recording/" + k if k else "",
                standard_albums=" | ".join(sorted(present[k])),
            )
        )
ks = sorted({r["recording"][-36:] for r in rows if r["recording"]})
failed = set()


def fetch(k, group=False, work=False):
    p = base / (("w" if work else "g" if group else "r") + k + ".gz")
    if p.exists() and (args.offline or time.time() - p.stat().st_mtime < 2592000):
        return
    try:
        if work:
            save(p, mb("recording/" + k, inc="work-rels"))
            return
        rs = []
        while True:
            if group:
                d = mb(
                    "release",
                    **{
                        "release-group": k,
                        "inc": "recordings+media",
                        "limit": 50,
                        "offset": len(rs),
                    },
                )
            else:
                d = mb(
                    "release",
                    recording=k,
                    type="album",
                    status="official",
                    inc="release-groups+artist-credits",
                    limit=100,
                    offset=len(rs),
                )
            rs += d["releases"]
            if len(rs) >= d["release-count"]:
                break
            if not d["releases"]:
                raise ValueError("Incomplete")
        if len(set(r["id"] for r in rs)) != len(rs):
            raise ValueError("Repeated page")
        save(p, rs)
    except Exception as e:
        failed.add(p)
        errors.append(p.stem + " " + audit.safe(e))
        print(errors[-1], flush=True)


def collect(keys, phase):
    print(phase, len(keys), flush=True)
    for i, k in enumerate(keys, 1):
        if i % 50 == 0:
            print(phase, i, "of", len(keys), flush=True)
        fetch(k, group=phase == "Albums", work=phase == "Works")


def artist(g):
    return "".join(
        a["name"] + a.get("joinphrase", "") for a in g.get("artist-credit", [])
    )


def groups():
    infos = {}
    found = defaultdict(set)
    other = defaultdict(set)
    done = set()
    for k in ks:
        p = base / ("r" + k + ".gz")
        if p in failed or not p.exists():
            continue
        done.add(k)
        for r in read(p):
            g = r["release-group"]
            if g["primary-type"] != "Album" or r.get("status") != "Official":
                continue
            if g.get("secondary-types"):
                other[k].update(g["secondary-types"])
                continue
            infos[g["id"]] = g
            found[k].add(g["id"])
    return infos, found, other, done


collect(ks, "Recordings")
infos, found, other, done = groups()
collect(infos, "Albums")


def norm(s):
    return "".join(
        c for c in unicodedata.normalize("NFKD", s.casefold()) if c.isalnum()
    )


def title(s):
    return norm(re.sub(r"\s*[\[(].*", "", s))


def tracks(x):
    return [
        t
        for m in x["media"]
        for t in ([m["pregap"]] if m.get("pregap") else []) + m.get("tracks", [])
    ]


def key(t):
    return t.get("recording", {}).get("id")


def available(a):
    return {t["foreignRecordingId"] for t in linked(a)}


def savecsv(name, data):
    def clean(v):
        if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")):
            return "'" + v
        return v

    with open(out / (name + ".csv"), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=data[0].keys() if data else headers[name])
        w.writeheader()
        for d in data:
            w.writerow({k: clean(v) for k, v in d.items()})


def join(z):
    return " | ".join(sorted(set(z)))


def ref(x):
    return "https://musicbrainz.org/release/" + x


def grp(x):
    return "https://musicbrainz.org/release-group/" + x


def rec(x):
    return "https://musicbrainz.org/recording/" + x


def label(g):
    return artist(infos[g]) + " — " + infos[g]["title"]


def edition(x):
    return re.search(
        r"deluxe|bonus|anniversary|expanded|collector|box[ -]?set|special edition|limited edition|reissue|remaster|promo|sampler|test pressing|extended edition|extra tracks|outtakes|demos|tour edition|exclusive",
        x["title"] + " " + x.get("disambiguation", ""),
        re.I,
    )


def choose(g):
    h = infos[g]
    p = base / ("g" + g + ".gz")
    if p in failed or not p.exists():
        return [], "Lookup incomplete"
    if artist(h) in ("Various Artists", "[unknown]", "") or re.search(
        r"greatest hits|best of|anthology|selected singles|complete recordings|in concert|^live (at|in)|soundtrack|various artists|compilation|box set",
        h["title"] + " " + h["disambiguation"],
        re.I,
    ):
        return [], "Collection or ambiguous group"
    if h["first-release-date"] > D["date"][:10]:
        return [], "Future issue at snapshot date"
    rs = read(p)
    orig = R.get(g, {}).get("reference_id")
    if R.get(g, {}).get("classification") in (
        "Expanded studio album",
        "Standard studio album",
    ):
        for x in rs:
            if x["id"] == orig:
                return [x], "Prior audit reference"
    if g in R and R[g]["classification"] not in ("Uncertain — manual review required",):
        return [], "Imported non-studio group"
    pool = [
        x
        for x in rs
        if x.get("status") == "Official"
        and x.get("date")
        and not edition(x)
        and not any(
            re.search("DVD|Blu-ray|VHS|video", m.get("format") or "", re.I)
            for m in x["media"]
        )
    ]
    if not pool:
        return [], "No dated regular issue"
    yr = min(x["date"][:4] for x in pool)
    if h.get("first-release-date") and yr > h["first-release-date"][:4]:
        return [], "First-year reference unclear"
    early = [x for x in pool if x["date"][:4] == yr]
    viable = [
        x
        for x in early
        if tracks(x)
        and all(key(t) for t in tracks(x))
        and all(
            m.get("track-count") == len(m.get("tracks", [])) and m["track-count"] > 0
            for m in x["media"]
        )
    ]
    if not viable:
        return [], "Original track list incomplete"
    sig = lambda x: tuple(map(key, tracks(x)))
    counts = defaultdict(set)
    for x in viable:
        counts[len(sig(x))].add(
            (x.get("country"), tuple(m.get("format") for m in x["media"]))
        )
    lengths = sorted(counts, key=lambda n: -len(counts[n]))
    if len(lengths) > 1 and len(counts[lengths[0]]) <= sum(
        len(counts[n]) for n in lengths[1:]
    ):
        return [], "Regional track counts tied"
    top = [x for x in viable if len(sig(x)) == lengths[0]]
    seen = set()
    result = []
    for x in sorted(
        top, key=lambda x: (not x.get("country"), -len(x["date"]), x["date"], x["id"])
    ):
        if sig(x) not in seen:
            result.append(x)
            seen.add(sig(x))
    return result, (
        "Multiple original sequences" if len(result) > 1 else "Original-year issue"
    )


catalog = {}
reason = {}
candidates = defaultdict(set)
potential = defaultdict(set)
alts = defaultdict(set)
known = defaultdict(set)
issues = []
for g, r in R.items():
    a = L[g]
    if r["classification"] == "Standard studio album":
        for t in a["tracks"]:
            alts[norm(r["artist"]), title(t["title"])].add(
                (r["artist"] + " — " + r["album"], t["foreignRecordingId"], t["title"])
            )
    if r["classification"] in (
        "Standard studio album",
        "Expanded studio album",
        "Uncertain — manual review required",
    ):
        for k in available(a):
            known[k].add(g)
for g in sorted(infos):
    refs, why = choose(g)
    reason[g] = why
    if not refs:
        issues.append(dict(album=label(g), group=grp(g), reason=why))
    for x in refs:
        rid = x["id"]
        catalog[rid] = (g, x)
        for t in tracks(x):
            k = key(t)
            alts[norm(artist(infos[g])), title(t["title"])].add(
                (label(g), k, t["title"])
            )
            if g in found.get(k, set()):
                candidates[k].add(rid)
for k in ks:
    for g in found[k]:
        if not any(catalog[r][0] == g for r in candidates[k]):
            potential[k].add(g)


def prior(row):
    return row["standard_albums"]


covered = {r["recording"][-36:] for r in rows if prior(r)}
needed = set()
# A bonus track on a different album does not establish standard coverage.
for k in ks:
    if k not in covered and candidates[k]:
        if any(catalog[rid][0] in known[k] for rid in candidates[k]):
            covered.add(k)
        else:
            needed.add(k)
# Exact set cover. Collapse mandatory choices before branching on a rare recording.
by_id = defaultdict(set)
for k in needed:
    for rid in candidates[k]:
        by_id[rid].add(k)


def score(selection):
    return (
        len(selection),
        sum(catalog[r][0] not in L for r in selection),
        sorted(selection),
    )


@functools.lru_cache(maxsize=50000)
def solve(left):
    if not left:
        return frozenset()
    forced = {next(iter(candidates[k])) for k in left if len(candidates[k]) == 1}
    if forced:
        return frozenset(forced) | solve(left.difference(*(by_id[r] for r in forced)))
    # Disjoint groups can be solved independently.
    component = {min(left)}
    todo = list(component)
    while todo:
        for rid in candidates[todo.pop()]:
            new = (by_id[rid] & left) - component
            todo.extend(new)
            component.update(new)
    if len(component) < len(left):
        return solve(frozenset(component)) | solve(left - component)
    k = min(left, key=lambda t: (len(candidates[t]), t))
    choices = {}
    for rid in sorted(candidates[k], key=lambda r: score([r])):
        choices.setdefault(left - by_id[rid], rid)
    return min((solve(rest) | {r} for rest, r in choices.items()), key=score)


chosen = solve(frozenset(needed))


def alternatives(row, k):
    return sorted(
        v
        for v in alts[norm(row["artist"]), title(row["title"])]
        if v[1] != k and title(row["title"])
    )


alt_ids = {
    k
    for row in rows
    if not prior(row) and not candidates[row["recording"][-36:]]
    for _, v, _ in alternatives(row, row["recording"][-36:])
    for k in [row["recording"][-36:], v]
    if k
}
collect(sorted(alt_ids), "Works")


@functools.lru_cache(None)
def works(k):
    p = base / ("w" + k + ".gz")
    if p in failed or not p.exists():
        return set()
    return {
        w["work"]["id"]
        for w in read(p)["relations"]
        if w["type"] == "performance" and w.get("work")
    }


def display(rid):
    g, x = catalog[rid]
    return (
        label(g)
        + " ("
        + x["date"]
        + ", "
        + str(x.get("country") or "region unknown")
        + ")"
    )


report = []
summary = []
plan = []
byrelease = defaultdict(list)
counts = Counter()
for row in rows:
    i = int(row["lidarr_id"])
    k = row["recording"][-36:]
    matches = chosen & candidates[k]
    held = prior(row)
    if not held and k in covered:
        held = join(
            label(catalog[r][0]) for r in candidates[k] if catalog[r][0] in known[k]
        )
    alt = []
    shared = set()
    poss = []
    if k and k not in covered | needed:
        for album, v, name in alternatives(row, k):
            common = works(v) & works(k)
            if common:
                alt.append(album + " — " + name + " " + rec(v))
                shared.update(common)
            else:
                poss.append(album + " — " + name + " " + rec(v))
    reasontext = ""
    if not k:
        status = "Uncertain"
        reasontext = "Missing MusicBrainz recording ID"
    elif held:
        status = "Already covered"
        reasontext = (
            "Linked on a standard listing"
            if prior(row)
            else "Same ID on disk in an edition under review and on a standard reference"
        )
    elif matches:
        status = "Obtainable"
        reasontext = "Same recording on an official standard issue"
    elif alt:
        status = "Alternative version"
        reasontext = "Same work but different recording ID. Audio identity unverified."
    elif k not in done or found[k] or poss:
        status = "Uncertain"
        reasontext = " | ".join(
            filter(
                None,
                [
                    "Studio candidate unresolved or recording outside accepted sequence"
                    if found[k]
                    else "",
                    "Similar title with different ID, no shared work confirmed"
                    if poss
                    else "",
                    "Lookup incomplete" if k not in done else "",
                ],
            )
        )
    else:
        status = "No studio match"
        reasontext = (
            "Only secondary album types found"
            if other[k]
            else "No official album returned for this recording"
        )
    entry = dict(
        type=row["type"],
        artist=row["artist"],
        source=row["release"],
        lidarr_id=i,
        track=row["title"],
        status=status,
        reason=reasontext,
        recording=row["recording"],
        already_present=held,
        minimum_set_album=join(display(r) for r in matches)
        if status == "Obtainable"
        else "",
        minimum_set_release=join(ref(r) for r in matches)
        if status == "Obtainable"
        else "",
        verified_options=join(display(r) + " " + ref(r) for r in candidates[k]),
        other_recordings=join(alt),
        work=join("https://musicbrainz.org/work/" + w for w in shared),
        title_only=join(poss),
        unresolved=join(
            label(g) + " · " + reason[g] + " " + grp(g) for g in potential[k]
        ),
        other_album_types=join(other[k]),
    )
    byrelease[i].append(entry)
    report.append(entry)
for i, items in byrelease.items():
    t = items[0]
    c = Counter(b["status"] for b in items)
    exact = c["Already covered"] + c["Obtainable"]
    n = len(items)
    full = (
        "Already covered"
        if c["Already covered"] == n
        else "Full with additions"
        if exact == n
        else "Partial"
        if exact
        else "No exact matches"
    )
    summary.append(
        dict(
            type=t["type"],
            artist=t["artist"],
            source=t["source"],
            lidarr_id=i,
            coverage=full,
            downloaded=n,
            selected=len(A[i]["tracks"]),
            already=c["Already covered"],
            obtainable=c["Obtainable"],
            alternative=c["Alternative version"],
            no_studio_match=c["No studio match"],
            uncertain=c["Uncertain"],
            minimum_set_matches=join(
                b["minimum_set_album"] for b in items if b["minimum_set_album"]
            ),
            uncovered_tracks=" | ".join(
                b["track"]
                for b in items
                if b["status"] not in ["Already covered", "Obtainable"]
            ),
            source_group=grp(A[i]["foreignAlbumId"]),
        )
    )
for rid in sorted(chosen):
    g, x = catalog[rid]
    relevant = [
        b
        for b in report
        if b["status"] == "Obtainable" and rid in candidates[b["recording"][-36:]]
    ]
    lid = L.get(g, {})
    plan.append(
        dict(
            artist=artist(infos[g]),
            album=infos[g]["title"],
            unique_recordings=len(set(b["recording"] for b in relevant)),
            track_occurrences=len(relevant),
            date=x["date"],
            country=x.get("country"),
            format=join(m.get("format") or "?" for m in x["media"]),
            album_tracks=len(tracks(x)),
            evidence=reason[g],
            group_in_library=g in R,
            lidarr_id=lid.get("id", ""),
            release_in_lidarr=any(
                t["foreignReleaseId"] == rid for t in lid.get("releases", [])
            ),
            release=ref(rid),
            group=grp(g),
            matched_titles=join(b["track"] for b in relevant),
            source_releases=join(b["artist"] + " — " + b["source"] for b in relevant),
        )
    )
plan.sort(key=lambda p: (-p["unique_recordings"], p["artist"], p["album"]))
stats = []
for kind in ["Single", "EP", "Compilation", "Total"]:
    sub = [s for s in summary if s["type"] == kind or kind == "Total"]
    c = Counter(s["coverage"] for s in sub)
    stats.append(
        [
            kind,
            len(sub),
            c["Already covered"],
            c["Full with additions"],
            c["Partial"],
            c["No exact matches"],
        ]
        + [
            sum(s[f] for s in sub)
            for f in (
                "downloaded",
                "already",
                "obtainable",
                "alternative",
                "no_studio_match",
                "uncertain",
            )
        ]
    )
full_ids = {s["lidarr_id"] for s in summary if s["coverage"] == "Full with additions"}
fullset = {
    r
    for r in chosen
    if any(
        ref(r) in t["minimum_set_release"] and t["lidarr_id"] in full_ids
        for t in report
    )
}
for x in plan:
    x["complete_source_set"] = x["release"] in {ref(r) for r in fullset}
headers = dict(
    studio_exceptions=["album", "group", "reason"],
    studio_minimum="artist album unique_recordings track_occurrences date country format album_tracks evidence group_in_library lidarr_id release_in_lidarr release group matched_titles source_releases complete_source_set".split(),
    studio_releases="type artist source lidarr_id coverage downloaded selected already obtainable alternative no_studio_match uncertain minimum_set_matches uncovered_tracks source_group".split(),
    studio_tracks="type artist source lidarr_id track status reason recording already_present minimum_set_album minimum_set_release verified_options other_recordings work title_only unresolved other_album_types".split(),
)
for name, data in [
    ("studio_tracks", report),
    ("studio_releases", summary),
    ("studio_minimum", plan),
    ("studio_exceptions", issues),
]:
    savecsv(name, data)
with open(out / "studio_coverage.md", "w", encoding="utf8") as file:

    def line(s=""):
        print(s, file=file)

    line("# Studio coverage · " + D["date"][:10])
    line(
        f"\n{len(done)} of {len(ks)} recording lookups completed. {len(chosen)} editions cover {len(needed)} additional distinct recordings among accepted candidates. {len(fullset)} of those editions contribute to fully covering {len(full_ids)} sources.\n"
    )
    line(
        "Only linked tracks present on disk count. Check selected versus downloaded before interpreting complete coverage. No studio match means no qualifying group was returned. Availability and audio identity remain unverified.\n"
    )
    line(
        "| Source | Releases | Already covered | Full with additions | Partial | No exact matches |"
    )
    line("|---|---:|---:|---:|---:|---:|")
    for z in stats:
        line("| " + " | ".join(map(str, z[:6])) + " |")
    line(
        "\n| Source | Tracks | Present | Obtainable | Alternate | No studio match | Uncertain |"
    )
    line("|---|---:|---:|---:|---:|---:|---:|")
    for z in stats:
        line("| " + " | ".join(map(str, [z[0]] + z[6:])) + " |")
    line("\n## Sources with all downloaded tracks matched\n")
    for item in summary:
        if item["coverage"] in ("Already covered", "Full with additions"):
            line(
                "- "
                + item["artist"]
                + " — "
                + item["source"]
                + " · "
                + (item["minimum_set_matches"] or "Already covered")
            )
    line("\n## Lookup and inventory errors\n")
    for e in errors + D["errors"]:
        line("- " + str(e))
    print(
        "Saved",
        file.name,
        "with",
        len(errors) + len(D["errors"]),
        "errors. Also check the first audit for unresolved editions.",
    )
