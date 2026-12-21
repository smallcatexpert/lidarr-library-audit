"""Read Lidarr through its local API and inventory music paths on a Docker host."""

import argparse
import datetime
import gzip
import http.client
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def docker(*args):
    return subprocess.check_output(
        ["docker", *args], text=True, stderr=subprocess.DEVNULL
    ).strip()


def connect(container):
    mounts = json.loads(docker("inspect", "--format", "{{json .Mounts}}", container))
    config = next(
        (
            Path(m["Source"]) / "config.xml"
            for m in mounts
            if m["Destination"] == "/config"
        ),
        None,
    )
    if config is None:
        sys.exit("No /config mount found. Check --container.")
    xml = ET.parse(config).getroot()
    key = xml.findtext("ApiKey")
    if not key:
        sys.exit("No local API key in Lidarr configuration.")
    port = int(xml.findtext("Port") or 8686)
    try:
        port = int(
            docker("port", container, str(port) + "/tcp")
            .splitlines()[0]
            .rsplit(":", 1)[1]
        )
    except (IndexError, subprocess.CalledProcessError):
        pass
    prefix = (xml.findtext("UrlBase") or "").strip("/")
    base = ("/" + prefix if prefix else "") + "/api/v1/"

    def get(endpoint):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
        try:
            conn.request("GET", base + endpoint, headers={"X-Api-Key": key})
            response = conn.getresponse()
            if response.status != 200:
                raise ValueError("HTTP " + str(response.status))
            data = json.loads(response.read())
            if not isinstance(data, dict if endpoint == "system/status" else list):
                raise ValueError("unexpected response")
            return data
        except Exception as e:
            reason = str(e) if type(e) is ValueError else type(e).__name__
            raise RuntimeError(endpoint + " failed (" + reason + ")") from None
        finally:
            conn.close()

    return get, mounts


def select(obj, fields):
    return {k: obj.get(k) for k in fields.split()}


def inventory(root, get, mounts):
    version = get("system/status")["version"]
    print("Lidarr", version, flush=True)
    artists = {
        str(a["id"]): select(a, "id artistName foreignArtistId path")
        for a in get("artist")
    }
    albums = get("album?includeAllArtistAlbums=true")
    data = dict(
        version=version,
        date=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        artists=artists,
        albums=[],
        files=[],
        errors=[],
        mounts=[
            dict(source=m["Source"], destination=m["Destination"])
            for m in mounts
            if m["Source"] != "/"
            and (
                root.is_relative_to(m["Source"])
                or Path(m["Source"]).is_relative_to(root)
            )
        ],
    )
    for n, a in enumerate(albums, 1):
        i = int(a["id"])
        row = select(
            a,
            "id artistId title foreignAlbumId releaseDate albumType secondaryTypes disambiguation",
        )
        row["releases"] = [
            select(
                r,
                "id foreignReleaseId title monitored releaseDate trackCount mediumCount disambiguation country format status",
            )
            for r in a.get("releases") or []
        ]
        row["reportedFiles"] = (a.get("statistics") or {}).get("trackFileCount")
        try:
            files = get("trackfile?albumId=" + str(i))
            row["trackFiles"] = []
            for f in files:
                if f.get("albumId", i) != i:
                    raise RuntimeError("trackfile album filter unsupported")
                item = select(f, "id albumId path relativePath size")
                if not item["path"] and item["relativePath"]:
                    item["path"] = str(
                        Path(artists[str(a["artistId"])]["path"]) / item["relativePath"]
                    )
                if not item["path"]:
                    raise RuntimeError("Missing track file path")
                row["trackFiles"].append(item)
            if files or row["reportedFiles"]:
                tracks = get("track?albumId=" + str(i))
                if any(t.get("albumId", i) != i for t in tracks):
                    raise RuntimeError("track album filter unsupported")
                row["tracks"] = [
                    select(
                        t,
                        "id albumId albumReleaseId title foreignTrackId foreignRecordingId trackNumber absoluteTrackNumber mediumNumber trackFileId duration",
                    )
                    for t in tracks
                ]
        except RuntimeError as exc:
            data["errors"].append(dict(albumId=i, error=str(exc)))
            if len(data["errors"]) >= 20:
                sys.exit("Repeated API failures. Snapshot left unchanged. " + str(exc))
        data["albums"].append(row)
        if n % 500 == 0:
            print(n, "of", len(albums), flush=True)
    extensions = set(
        ".flac .mp3 .m4a .aac .ogg .opus .wav .wma .aiff .ape .wv .dsf .alac .aif".split()
    )
    for directory, _, names in os.walk(
        root, onerror=lambda e: data["errors"].append(dict(directory=e.filename))
    ):
        data["files"].extend(
            str(Path(directory) / n)
            for n in names
            if Path(n).suffix.lower() in extensions
        )
    return data


if __name__ == "__main__":
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--container", default="lidarr")
    p.add_argument(
        "--music", type=Path, required=True, help="Music directory on the Docker host"
    )
    p.add_argument("--out", type=Path, default=Path.home() / "lidarr-audit-data")
    args = p.parse_args()
    args.music = args.music.absolute()
    args.out.mkdir(parents=True, exist_ok=True)
    if not args.music.is_dir() or not args.out.is_dir():
        sys.exit("Check music and output directories.")
    try:
        data = inventory(args.music, *connect(args.container))
    except subprocess.CalledProcessError:
        sys.exit("Could not inspect container. Check Docker and --container.")
    except RuntimeError as exc:
        sys.exit(str(exc))
    dst = args.out / "lidarr_inventory.json.gz"
    tmp = dst.with_suffix(".gz.part")
    with gzip.open(tmp, "wt", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False)
    tmp.replace(dst)
    print(dst, len(data["files"]), "audio paths,", len(data["errors"]), "errors")
