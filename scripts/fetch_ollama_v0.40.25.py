from __future__ import annotations

import concurrent.futures
import hashlib
import shutil
import subprocess
from pathlib import Path

URL = "https://github.com/ollama/ollama/releases/download/v0.40.25/OllamaSetup.exe"
TOTAL = 2_108_669_680
EXPECTED_SHA256 = "60604424688d1f4faf091db6fc83b7c995124f2f5880ef49385108cd8fad2489"

TEMP = Path(__import__("os").environ["TEMP"])
PREFIX = TEMP / "OllamaSetup-v0.40.25.exe"
PARTS_DIR = TEMP / "Ollama-v0.40.25-parts"
OUTPUT = TEMP / "OllamaSetup-v0.40.25.complete.exe"


def download_part(index: int, start: int, end: int) -> Path:
    part = PARTS_DIR / f"part-{index}.bin"
    headers = PARTS_DIR / f"part-{index}.headers.txt"
    log = PARTS_DIR / f"part-{index}.log"
    expected = end - start + 1
    if part.exists() and part.stat().st_size == expected:
        print(f"Part {index}: already complete ({expected:,} bytes)", flush=True)
        return part
    if part.exists():
        part.unlink()
    command = [
        "curl.exe", "-fL", "--retry", "5", "--retry-all-errors",
        "--retry-delay", "2", "--connect-timeout", "30",
        "-D", str(headers), "-H", f"Range: bytes={start}-{end}",
        "-o", str(part), URL,
    ]
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, check=False)
    if result.returncode != 0:
        detail = log.read_text(encoding="utf-8", errors="replace")[-1500:]
        raise RuntimeError(f"Part {index} curl failed ({result.returncode}): {detail}")
    if not part.exists() or part.stat().st_size != expected:
        actual = part.stat().st_size if part.exists() else 0
        raise RuntimeError(f"Part {index} size mismatch: expected {expected}, got {actual}")
    header_text = headers.read_text(encoding="ascii", errors="replace")
    expected_range = f"bytes {start}-{end}/{TOTAL}"
    if expected_range not in header_text:
        raise RuntimeError(f"Part {index} Content-Range mismatch; expected {expected_range}")
    print(f"Part {index}: verified {expected:,} bytes", flush=True)
    return part


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> None:
    if not PREFIX.exists():
        raise FileNotFoundError(f"Resumable prefix not found: {PREFIX}")
    prefix_size = PREFIX.stat().st_size
    if not 0 < prefix_size < TOTAL:
        raise RuntimeError(f"Unexpected prefix size: {prefix_size}")
    PARTS_DIR.mkdir(parents=True, exist_ok=True)
    remaining = TOTAL - prefix_size
    chunk_size = (remaining + 3) // 4
    ranges = []
    start = prefix_size
    for index in range(4):
        end = min(TOTAL - 1, start + chunk_size - 1)
        if start <= end:
            ranges.append((index, start, end))
            start = end + 1
    if start != TOTAL:
        raise RuntimeError("Internal range calculation error.")

    print(f"Existing verified prefix candidate: {prefix_size:,} bytes", flush=True)
    print(f"Downloading {len(ranges)} missing ranges in parallel.", flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
        futures = [
            executor.submit(download_part, index, part_start, part_end)
            for index, part_start, part_end in ranges
        ]
        parts = [future.result() for future in futures]

    assembling = OUTPUT.with_suffix(".assembling")
    with assembling.open("wb") as out:
        with PREFIX.open("rb") as source:
            shutil.copyfileobj(source, out, 8 * 1024 * 1024)
        for part in parts:
            with part.open("rb") as source:
                shutil.copyfileobj(source, out, 8 * 1024 * 1024)

    actual_size = assembling.stat().st_size
    if actual_size != TOTAL:
        raise RuntimeError(f"Final size mismatch: expected {TOTAL}, got {actual_size}")
    digest = sha256(assembling)
    print(f"Final SHA256: {digest}", flush=True)
    if digest != EXPECTED_SHA256:
        raise RuntimeError("Final SHA256 does not match the official GitHub release digest.")
    if OUTPUT.exists():
        OUTPUT.unlink()
    assembling.replace(OUTPUT)
    print(f"VERIFIED_INSTALLER={OUTPUT}", flush=True)
    print(f"SIZE_BYTES={actual_size}", flush=True)


if __name__ == "__main__":
    main()
