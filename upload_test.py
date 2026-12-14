"""Generate exact-size UTF-8 files and benchmark a loopback HTTPS upload API."""
import argparse
import getpass
import os
import secrets
import subprocess
import csv
import http.client
import json
import math
import re
import ssl
import sys
import tempfile
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

PARAGRAPH = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit, sed do eiusmod "
    "tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, "
    "quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo "
    "consequat. Duis aute irure dolor in reprehenderit in voluptate velit esse "
    "cillum dolore eu fugiat nulla pariatur. Excepteur sint occaecat cupidatat "
    "non proident, sunt in culpa qui officia deserunt mollit anim id est laborum.\n"
).encode("utf-8")
BLOCK = PARAGRAPH * 256
UNITS = {"": 1, "B": 1, "KB": 1000, "MB": 10**6, "GB": 10**9,
         "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3}


FIELD_NAME = re.compile(r"[A-Za-z0-9_.\[\]-]+")


def parse_form(value):
    name, separator, text = value.partition("=")
    if not separator or not FIELD_NAME.fullmatch(name):
        raise argparse.ArgumentTypeError("Expected NAME=VALUE with a valid multipart field name")
    return name, text


def parse_size(value):
    match = re.fullmatch(r"(\d+)\s*([A-Z]*)", value.upper())
    if not match or match[2] not in UNITS or int(match[1]) == 0:
        raise argparse.ArgumentTypeError("Use positive bytes or a size like 10MiB")
    return int(match[1]) * UNITS[match[2]]


def generate(directory, count, size, run_id):
    paths = []
    for i in range(count):
        path = directory / f"lorem-{run_id}-{i:06}.txt"
        # The index guarantees uniqueness even for very small files.
        suffix = f"{i:x}".zfill(len(f"{count - 1:x}")).encode()
        prefix = ("Lorem ipsum — " + run_id + "\n").encode("utf-8")
        remaining = size - len(suffix)
        with path.open("xb") as out:
            if remaining >= len(prefix):
                out.write(prefix)
                remaining -= len(prefix)
            # ASCII filler can be split at any byte without breaking UTF-8.
            while remaining:
                written = min(remaining, len(BLOCK))
                out.write(BLOCK[:written])
                remaining -= written
            out.write(suffix)
        paths.append(path)
    return paths


def upload(path, args, context):
    started = time.perf_counter()
    status, error = None, ""
    conn = http.client.HTTPSConnection(args.url.hostname, args.url.port,
                                       timeout=args.timeout, context=context)
    try:
        head = tail = b""
        content_type = "text/plain; charset=utf-8"
        if not args.raw:
            boundary = uuid.uuid4().hex
            head = b"".join(
                (f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n'
                 f'Content-Type: text/plain; charset=utf-8\r\n\r\n{value}\r\n').encode()
                for name, value in args.form
            )
            head += (f'--{boundary}\r\nContent-Disposition: form-data; '
                    f'name="{args.field}"; filename="{path.name}"\r\n'
                    f'Content-Type: {content_type}\r\n\r\n').encode()
            tail = f"\r\n--{boundary}--\r\n".encode()
            content_type = f"multipart/form-data; boundary={boundary}"
        target = (args.url.path or "/").replace("{filename}", path.name)
        if args.url.query:
            target += "?" + args.url.query
        with path.open("rb") as source:
            conn.putrequest(args.method, target)
            conn.putheader("Content-Type", content_type)
            conn.putheader("Content-Length", str(len(head) + args.size + len(tail)))
            conn.putheader("Connection", "close")
            conn.endheaders()
            if head:
                conn.send(head)
            while chunk := source.read(256 * 1024):
                conn.send(chunk)
            if tail:
                conn.send(tail)
            with conn.getresponse() as response:
                status = response.status
                while response.length != 0 and response.read(65536):
                    pass
                if response.length:
                    error = "Incomplete response"
                elif not 200 <= status < 300:
                    error = f"HTTP {status}"
    except (OSError, http.client.HTTPException, ValueError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        conn.close()
    return dict(filename=path.name, bytes=args.size, status=status, error=error,
                seconds=time.perf_counter() - started)


def report(directory, args, rows, generation, elapsed):
    times = sorted(row["seconds"] for row in rows)
    passed = sum(not row["error"] for row in rows)
    summary = dict(
        endpoint=args.url._replace(query="").geturl(), method=args.method,
        field=None if args.raw else args.field, tls_verified=not args.insecure,
        threads=args.threads, files=len(rows), bytes_per_file=args.size,
        succeeded=passed, failed=len(rows) - passed,
        statuses=dict(Counter(str(r["status"] or "no response") for r in rows)),
        generation_seconds=generation, upload_seconds=elapsed,
        total_seconds=generation + elapsed, attempts_per_second=len(rows) / elapsed,
        successful_MiB_per_second=passed * args.size / 2**20 / elapsed,
        latency_seconds={f"p{p}": times[math.ceil(p * len(times) / 100) - 1]
                         for p in (50, 95, 99, 100)})
    with (directory / "uploads.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    data = json.dumps(summary, indent=2)
    (directory / "summary.json").write_text(data + "\n", encoding="utf-8")
    print(data)
    if passed < len(rows):
        print("First failure:", next(r["error"] for r in rows if r["error"]), file=sys.stderr)
    return int(passed < len(rows))


def load_client_identity(context, bundle):
    if not bundle.is_file():
        raise ValueError(f"Client certificate file not found: {bundle}")
    password = getpass.getpass("Client .p12 password (Enter if empty): ")
    # Encrypt the temporary PEM key with a separate per-run password.
    temporary_password = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as folder:
        pem = Path(folder) / "identity.pem"
        result = subprocess.run(
            ["openssl", "pkcs12", "-in", str(bundle), "-out", str(pem),
             "-passin", "stdin", "-passout", "env:UPLOAD_PEM_SECRET"],
            input=(password + "\n").encode(), capture_output=True,
            env={**os.environ, "UPLOAD_PEM_SECRET": temporary_password},
        )
        if result.returncode:
            raise ValueError("OpenSSL could not read the .p12. Check the password and bundle format.")
        try:
            context.load_cert_chain(pem, password=temporary_password)
        except ssl.SSLError as exc:
            raise ValueError("Expected a client certificate and matching private key in the .p12") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", type=urlsplit, help="Local HTTPS URL, optional {filename} in path")
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--size", type=parse_size, required=True, help="Bytes, KB/MB/GB or KiB/MiB/GiB")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=60, help="Socket timeout in seconds")
    parser.add_argument("--method", choices=["POST", "PUT"], default="POST")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--field", default="file", help="Multipart field name")
    mode.add_argument("--raw", action="store_true", help="Send plain text request bodies")
    parser.add_argument("--form", action="append", type=parse_form, default=[], metavar="NAME=VALUE",
                        help="Extra multipart text field for every upload (repeatable)")
    parser.add_argument("--p12", type=Path, help="PKCS#12 client identity for mutual TLS")
    tls = parser.add_mutually_exclusive_group()
    tls.add_argument("--ca", help="PEM CA or self-signed server certificate")
    tls.add_argument("--insecure", action="store_true", help="Disable server verification for local testing")
    parser.add_argument("--output", type=Path, default=Path("runs"))
    parser.add_argument("--keep-files", action="store_true")
    args = parser.parse_args(argv)
    if (args.url.scheme != "https" or args.url.hostname not in ("localhost", "127.0.0.1", "::1")
            or args.url.username is not None or args.url.fragment):
        parser.error("Use HTTPS on localhost, 127.0.0.1 or [::1] without credentials or fragments")
    try:
        if args.url.port == 0:
            parser.error("Invalid port")
        args.url.geturl().encode("ascii")
    except ValueError as exc:
        parser.error(str(exc))
    if min(args.count, args.threads, args.timeout) <= 0 or not math.isfinite(args.timeout):
        parser.error("Count, threads and timeout must be positive and finite")
    if args.size < len(f"{args.count - 1:x}"):
        parser.error("Increase file size to fit the unique hexadecimal file index")
    if args.raw and args.form:
        parser.error("--form requires multipart uploads and cannot be used with --raw")
    if not FIELD_NAME.fullmatch(args.field):
        parser.error("Invalid multipart field name")
    context = ssl.create_default_context(cafile=args.ca)
    if args.p12:
        try:
            load_client_identity(context, args.p12)
        except EOFError:
            parser.error("No password input available for --p12")
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    if args.insecure:
        print("Warning: TLS certificate verification disabled", file=sys.stderr)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    run_id = uuid.uuid4().hex
    directory = args.output / run_id
    directory.mkdir(parents=True)
    print(f"Run directory: {directory.resolve()}", flush=True)
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        folder = directory / "files" if args.keep_files else Path(tmp)
        folder.mkdir(exist_ok=True)
        start = time.perf_counter()
        paths = generate(folder, args.count, args.size, run_id)
        print(f"Uploading {len(paths)} files with {args.threads} worker(s)", flush=True)
        ready = time.perf_counter()
        with ThreadPoolExecutor(max_workers=args.threads) as pool:
            rows = list(pool.map(lambda path: upload(path, args, context), paths))
        elapsed = time.perf_counter() - ready
    return report(directory, args, rows, ready - start, elapsed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:
        sys.exit(f"Setup or filesystem error: {exc}")
