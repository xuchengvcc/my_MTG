#!/usr/bin/env python3
import argparse
import concurrent.futures
import datetime
import email.utils
import fcntl
import gzip
import io
import json
import os
import random
import time
import urllib.error
import urllib.request
from pathlib import Path

BULK_INDEX = "https://api.scryfall.com/bulk-data/default-cards"
VARIANTS = ("normal", "border_crop", "art_crop")
CONCURRENCY = int(os.environ.get("PRINTINGS_CONCURRENCY", "4"))
MAX_ATTEMPTS = 5
REQUEST_TIMEOUT = 45
MAX_IMAGE_BYTES = 50 * 1024 * 1024
USER_AGENT = "ManabrewPrintingCache/1.0"


def request(url, accept):
    return urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": accept},
    )


def retry_delay(error, attempt):
    if isinstance(error, urllib.error.HTTPError):
        value = error.headers.get("Retry-After")
        if value:
            try:
                return min(120, max(0, int(value)))
            except ValueError:
                pass
            try:
                parsed = email.utils.parsedate_to_datetime(value)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=datetime.timezone.utc)
                return min(
                    120,
                    max(
                        0,
                        (parsed - datetime.datetime.now(datetime.timezone.utc)).total_seconds(),
                    ),
                )
            except (TypeError, ValueError):
                pass
    return min(30, 2 ** (attempt - 1)) + random.uniform(0, 0.25)


def fetch_json(url):
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(
                request(url, "application/json"), timeout=REQUEST_TIMEOUT
            ) as response:
                return json.load(response)
        except Exception as error:
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(retry_delay(error, attempt))


def download_bulk(url, destination):
    temporary = destination.with_suffix(destination.suffix + ".part")
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(
                request(url, "application/gzip"), timeout=REQUEST_TIMEOUT
            ) as response, temporary.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    output.write(chunk)
            os.replace(temporary, destination)
            return
        except Exception as error:
            temporary.unlink(missing_ok=True)
            if attempt == MAX_ATTEMPTS:
                raise
            time.sleep(retry_delay(error, attempt))


def image_key(url):
    from urllib.parse import urlsplit

    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "cards.scryfall.io":
        raise ValueError(f"unexpected image URL: {url}")
    key = parsed.path.lstrip("/")
    parts = key.split("/")
    if (
        len(parts) != 5
        or parts[0] not in VARIANTS
        or parts[1] not in {"front", "back"}
        or any(not part or part in {".", ".."} for part in parts)
        or not key.endswith((".jpg", ".png"))
    ):
        raise ValueError(f"unexpected image key: {key}")
    return key


def image_faces(card):
    faces = card.get("card_faces")
    if isinstance(faces, list):
        with_images = [face for face in faces if face.get("image_uris")]
        if with_images:
            return with_images
    return [card] if card.get("image_uris") else []


def missing_images(bulk_path, cache_dir, limit):
    tasks = []
    seen = set()
    stop = False
    with gzip.open(bulk_path, "rt", encoding="utf-8") as lines:
        for line_number, line in enumerate(lines, 1):
            card = json.loads(line)
            if card.get("lang") != "en" or "paper" not in card.get("games", []):
                continue
            for face in image_faces(card):
                for variant in VARIANTS:
                    url = face["image_uris"].get(variant)
                    if not url:
                        continue
                    key = image_key(url)
                    if key in seen:
                        continue
                    seen.add(key)
                    destination = cache_dir / key
                    if destination.is_file() and destination.stat().st_size > 0:
                        continue
                    tasks.append((key, url))
                    if limit and len(tasks) >= limit:
                        stop = True
                        break
                if stop:
                    break
            if stop:
                break
    return tasks


def fetch_image(task, cache_dir):
    key, url = task
    destination = cache_dir / key
    temporary = destination.with_suffix(destination.suffix + ".part")
    destination.parent.mkdir(parents=True, exist_ok=True)
    last_error = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(
                request(url, "image/avif,image/webp,image/*"), timeout=REQUEST_TIMEOUT
            ) as response:
                expected = response.headers.get("Content-Length")
                expected_bytes = int(expected) if expected else None
                if expected_bytes is not None and expected_bytes > MAX_IMAGE_BYTES:
                    raise ValueError(f"image too large: {expected_bytes}")
                body = response.read(MAX_IMAGE_BYTES + 1)
            if not body:
                raise ValueError("empty image")
            if len(body) > MAX_IMAGE_BYTES:
                raise ValueError("image exceeds size limit")
            if expected_bytes is not None and len(body) != expected_bytes:
                raise ValueError(f"truncated image: {len(body)} != {expected_bytes}")
            if not (body.startswith(b"\xff\xd8\xff") or body.startswith(b"\x89PNG\r\n\x1a\n")):
                raise ValueError("response is not a JPEG or PNG")
            with temporary.open("wb") as output:
                output.write(body)
            os.replace(temporary, destination)
            return {"key": key, "bytes": len(body), "error": None}
        except urllib.error.HTTPError as error:
            last_error = f"HTTP {error.code}"
            retryable = error.code == 408 or error.code == 429 or error.code >= 500
            if not retryable or attempt == MAX_ATTEMPTS:
                break
            time.sleep(retry_delay(error, attempt))
        except Exception as error:
            last_error = str(error)
            if attempt == MAX_ATTEMPTS:
                break
            time.sleep(retry_delay(error, attempt))
        finally:
            temporary.unlink(missing_ok=True)
    return {"key": key, "bytes": 0, "error": last_error}


def write_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    os.replace(temporary, path)


def main():
    parser = argparse.ArgumentParser(description="Cache English paper printings from Scryfall")
    parser.add_argument("--cache-dir", type=Path, default=Path("/opt/my_mtg/art-cache/image-cache"))
    parser.add_argument("--state-dir", type=Path, default=Path("/opt/my_mtg/state"))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be non-negative")
    if not 1 <= CONCURRENCY <= 16:
        parser.error("PRINTINGS_CONCURRENCY must be between 1 and 16")

    args.state_dir.mkdir(parents=True, exist_ok=True)
    lock_handle = (args.state_dir / "printings-download.lock").open("a")
    try:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("another printing download is already running", flush=True)
        return 2
    manifest = fetch_json(BULK_INDEX)
    bulk_path = args.state_dir / "printings-default-cards.jsonl.gz"
    download_bulk(manifest["jsonl_download_uri"], bulk_path)
    tasks = missing_images(bulk_path, args.cache_dir, args.limit)
    print(f"bulk_updated_at={manifest['updated_at']}", flush=True)
    print(f"pending_images={len(tasks)} concurrency={CONCURRENCY}", flush=True)

    fetched = 0
    failed = []
    downloaded_bytes = 0
    completed_count = 0

    def record(future):
        nonlocal fetched, downloaded_bytes, completed_count
        result = future.result()
        if result["error"]:
            failed.append(result)
        else:
            fetched += 1
            downloaded_bytes += result["bytes"]
        completed_count += 1
        if completed_count % 100 == 0 or completed_count == len(tasks):
            print(
                f"progress={completed_count}/{len(tasks)} fetched={fetched} failed={len(failed)} "
                f"bytes={downloaded_bytes}",
                flush=True,
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
        pending = set()
        for task in tasks:
            pending.add(pool.submit(fetch_image, task, args.cache_dir))
            if len(pending) >= CONCURRENCY:
                finished, pending = concurrent.futures.wait(
                    pending, return_when=concurrent.futures.FIRST_COMPLETED
                )
                for future in finished:
                    record(future)
        while pending:
            finished, pending = concurrent.futures.wait(
                pending, return_when=concurrent.futures.FIRST_COMPLETED
            )
            for future in finished:
                record(future)

    report = {
        "bulk_updated_at": manifest["updated_at"],
        "completed_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "scope": "lang=en and games includes paper; all card faces; normal, border_crop, art_crop",
        "limit": args.limit,
        "pending": len(tasks),
        "fetched": fetched,
        "failed": len(failed),
        "downloaded_bytes": downloaded_bytes,
        "failures": failed,
    }
    report_path = args.report or args.state_dir / "printings-download-report.json"
    write_report(report_path, report)
    print(f"report={report_path}", flush=True)
    if failed:
        print(f"first_failures={failed[:5]}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
