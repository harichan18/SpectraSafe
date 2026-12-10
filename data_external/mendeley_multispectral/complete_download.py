"""Download every missing mendeley_multispectral file from the Mendeley public API list.

Reads sibling public_api.json, downloads missing files into raw/<folder_id>/
with browser UA + Referer, skips files already on disk with correct size+sha256,
verifies size/sha256 (and JPEG magic) before atomic replace. The 32 identical
Acquisition_v141.exe copies are downloaded as inert data files only - NEVER executed.
Stdlib only. Run from project root: .venv\\Scripts\\python.exe -I data_external\\mendeley_multispectral\\complete_download.py
"""
from __future__ import annotations
import argparse, hashlib, json, os, sys, tempfile, time, urllib.error, urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
TRANSIENT = {408, 429, 500, 502, 503, 504}

def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024*1024), b""):
            h.update(b)
    return h.hexdigest()

def download_one(entry, raw_dir, ds_id, version, timeout, retries):
    fname = entry["filename"]; folder = entry.get("folder_id") or ""
    rel = f"{folder}/{fname}" if folder else fname
    details = entry.get("content_details") or {}
    exp_size = details.get("size", entry.get("size"))
    exp_sha = (details.get("sha256_hash") or "").lower() or None
    url = details.get("download_url") or f"https://data.mendeley.com/public-files/datasets/{ds_id}/files/{entry.get('id')}/file_downloaded"
    referer = f"https://data.mendeley.com/datasets/{ds_id}/{version}"
    dest = Path(raw_dir) / folder / fname if folder else Path(raw_dir) / fname
    note = ""
    if dest.is_file():
        sz = dest.stat().st_size
        if exp_size is None or sz == exp_size:
            if exp_sha is None:
                return {"rel": rel, "status": "skipped", "bytes": sz, "sha256": None, "attempts": 0, "error": None, "url": url, "note": "size-only (no sha in API)"}
            sha = sha256_file(dest)
            if sha == exp_sha:
                return {"rel": rel, "status": "skipped", "bytes": sz, "sha256": sha, "attempts": 0, "error": None, "url": url, "note": "already correct"}
            note = f"existing sha mismatch {sha[:12]} vs expected {exp_sha[:12]}; redownloading"
        else:
            note = f"existing size mismatch {sz} vs expected {exp_size}; redownloading"
    last_err = None
    for attempt in range(1, retries+1):
        tmp_path = None
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": referer, "Accept": "*/*"})
            h = hashlib.sha256(); total = 0; first2 = b""
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                with tempfile.NamedTemporaryFile(mode="wb", dir=str(dest.parent), prefix=".dl-", suffix=".part", delete=False) as tmp:
                    tmp_path = Path(tmp.name)
                    while True:
                        chunk = resp.read(65536)
                        if not chunk: break
                        if len(first2) < 2: first2 += chunk[:2-len(first2)]
                        tmp.write(chunk); h.update(chunk); total += len(chunk)
            digest = h.hexdigest()
            err = None
            if exp_size is not None and total != exp_size: err = f"size mismatch downloaded {total} expected {exp_size}"
            elif exp_sha and digest != exp_sha: err = f"sha256 mismatch downloaded {digest[:16]} expected {exp_sha[:16]}"
            elif dest.suffix.lower() in (".jpg", ".jpeg") and first2 != b"\xff\xd8": err = f"bad JPEG magic {first2.hex()}"
            if err:
                last_err = err
                if tmp_path and tmp_path.exists(): tmp_path.unlink()
                if attempt < retries: time.sleep(min(8, 0.5*2**(attempt-1)))
                continue
            os.replace(str(tmp_path), str(dest))
            return {"rel": rel, "status": "downloaded", "bytes": total, "sha256": digest, "attempts": attempt, "error": None, "url": url, "note": note}
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code} {e.reason}"
            if tmp_path and Path(tmp_path).exists(): Path(tmp_path).unlink()
            if e.code not in TRANSIENT or attempt >= retries: break
        except Exception as e:
            last_err = f"{type(e).__name__}: {e}"
            if tmp_path and Path(tmp_path).exists(): Path(tmp_path).unlink()
            if attempt >= retries: break
        time.sleep(min(8, 0.5*2**(attempt-1)))
    return {"rel": rel, "status": "failed", "bytes": 0, "sha256": None, "attempts": retries, "error": last_err, "url": url, "note": note}

def main(argv=None):
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Complete mendeley_multispectral download (inert EXE copies, never executed).")
    ap.add_argument("--public-api", type=Path, default=here/"public_api.json")
    ap.add_argument("--raw-dir", type=Path, default=here/"raw")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--retries", type=int, default=4)
    ap.add_argument("--timeout", type=int, default=60)
    ap.add_argument("--limit", type=int, default=0, help="only process first N entries (testing)")
    ap.add_argument("--report", type=Path, default=here/"complete_download_report.json")
    a = ap.parse_args(argv)
    started = datetime.now(timezone.utc).isoformat()
    payload = json.loads(Path(a.public_api).read_text(encoding="utf-8"))
    ds_id = str(payload.get("id") or "b7cwddkcjm"); version = payload.get("version") or 3
    entries = sorted(payload.get("files") or [], key=lambda e: f"{e.get('folder_id') or ''}/{e.get('filename') or ''}")
    expected_total = len(entries)
    if a.limit: entries = entries[:a.limit]
    print(f"dataset={ds_id} version={version} expected_total={expected_total} processing={len(entries)} raw={a.raw_dir}")
    results = []; done = 0
    with ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(download_one, e, a.raw_dir, ds_id, version, a.timeout, a.retries): e for e in entries}
        for fut in as_completed(futs):
            results.append(fut.result()); done += 1
            if done % 50 == 0 or done == len(entries):
                c = Counter(r["status"] for r in results)
                print(f"progress {done}/{len(entries)} downloaded={c.get('downloaded',0)} skipped={c.get('skipped',0)} failed={c.get('failed',0)}", flush=True)
    results.sort(key=lambda r: r["rel"])
    final_counts = Counter(); final_total = 0
    if Path(a.raw_dir).is_dir():
        for p in Path(a.raw_dir).rglob("*"):
            if p.is_file() and not p.name.startswith(".dl-"):
                final_counts[p.suffix.lower()] += 1; final_total += 1
    failures = [{"rel": r["rel"], "error": r["error"], "url": r["url"], "attempts": r["attempts"], "note": r.get("note") or ""} for r in results if r["status"] == "failed"]
    report = {
        "source_slug": "mendeley_multispectral", "dataset_id": ds_id, "version": version,
        "started_at": started, "finished_at": datetime.now(timezone.utc).isoformat(),
        "expected_total": expected_total, "processed_this_run": len(results),
        "downloaded": sum(1 for r in results if r["status"] == "downloaded"),
        "skipped_already_correct": sum(1 for r in results if r["status"] == "skipped"),
        "failed_count": len(failures), "failures": failures,
        "final_on_disk_total": final_total, "final_on_disk_by_suffix": dict(sorted(final_counts.items())),
        "exe_note": "Acquisition_v141.exe copies stored as inert data files only; never executed.",
        "results": results,
    }
    tmp = Path(a.report).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(report, indent=2, sort_keys=True)+"\n", encoding="utf-8"); tmp.replace(Path(a.report))
    print(f"downloaded={report['downloaded']} skipped={report['skipped_already_correct']} failed={report['failed_count']}")
    print(f"final_on_disk_total={final_total} by_suffix={dict(sorted(final_counts.items()))}")
    for f in failures[:50]: print(f"FAIL {f['rel']}: {f['error']}")
    print(f"report: {a.report}")
    return 1 if failures else 0

if __name__ == "__main__":
    raise SystemExit(main())
