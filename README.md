# REST Service Tester

Generate unique, exact-size UTF-8 Lorem Ipsum files and upload them to a local HTTPS
service. Compare sequential and concurrent runs using the JSON summary and per-file CSV.

**Before running a test**, allow at least `count × size` in free space on the client.
The utility generates the entire batch before uploading. It sends real requests and
leaves uploaded files on the server. Check server storage between runs.

## Step-by-step guide

### 1. Open the project in Terminal

On macOS, adjust the path if you cloned the repository elsewhere.

```sh
cd "$HOME/code/REST Service Tester"
```

### 2. Check prerequisites

```sh
python3 --version
openssl version
```

Use Python 3.10 or newer. No pip packages are required. The `--p12` option
requires OpenSSL on your PATH. Use OpenSSL 1.1.1 or newer for the HTTPS tests.

### 3. Verify the utility

```sh
python3 -m unittest -v
python3 upload_test.py --help
```

Check that the tests pass and the HTTPS test wasn't skipped. The tests use temporary
certificates and local socket pairs. They run independently of Docker.

### 4. Configure certificates

For mutual TLS, copy your PKCS#12 client certificate and matching private key
bundle into the Git-ignored `certs/` directory. The examples also use a PEM
certificate to verify the server. Adjust the source filenames as needed.

```sh
mkdir -p certs
cp "$HOME/Downloads/client.p12" ./certs/client.p12
cp "$HOME/Downloads/server.crt" ./certs/server.crt
```

- **Client authentication** uses `--p12 ./certs/client.p12`. Omit it if the service doesn't require a client certificate.
- **Server verification** uses `--ca ./certs/server.crt`. Supply the issuing CA or self-signed server certificate. The hostname or IP in the URL must match the certificate. Omit `--ca` if Python already trusts the server.
- **Local testing without server verification** is possible by replacing `--ca ./certs/server.crt` with `--insecure`. This keeps client authentication enabled when using `--p12`, but skips verification of the server's identity.

### 5. Check the Docker service

```sh
docker ps
```

Find the published host port in the **PORTS** column. For example,
`127.0.0.1:8443->443/tcp` means you should connect to port `8443`.
Only HTTPS URLs on `localhost`, `127.0.0.1` or `[::1]` are accepted.
The client doesn't follow redirects.

The examples assume a multipart POST to `https://localhost:8443/files/upload`
with a file field named `file` and a text field named `directory`.
Replace these values with your endpoint's settings. Remove any unsupported fields.

### 6. Test one small file

```sh
python3 upload_test.py https://localhost:8443/files/upload \
  --count 1 --size 1KiB --threads 1 \
  --p12 ./certs/client.p12 --ca ./certs/server.crt \
  --field file --form "directory=/testing" \
  --keep-files
```

Enter your client certificate password at the hidden prompt. Press Enter for an
empty password. The utility prompts once per run, removes the temporary encrypted
key before generating files and shares the loaded identity across all workers.

Check the printed summary for `"succeeded": 1` and `"failed": 0`. Verify the file
arrived in the expected directory. If the request failed, inspect the status and
error in `uploads.csv` before increasing the workload.

### 7. Add POST variables

Use `--field` for the file parameter name. Repeat `--form NAME=VALUE` for each
additional UTF-8 text field. Every request receives the same values.

```sh
python3 upload_test.py https://localhost:8443/files/upload \
  --count 1 --size 1MiB \
  --p12 ./certs/client.p12 --ca ./certs/server.crt \
  --field file \
  --form "directory=/testing" \
  --form "description=Load test" \
  --form "overwrite=true" \
  --form "category=123"
```

Use `overwrite=true` only if replacing existing files is intended. Repeated names,
empty values and embedded equals signs are supported. To send JSON as a text field,
append `--form 'metadata={"author":"Jon","priority":1}'`.

If the endpoint expects a raw text PUT, omit `--field` and `--form`. The utility
replaces `{filename}` in the URL path with each generated filename.

```sh
python3 upload_test.py 'https://localhost:8443/files/{filename}' \
  --method PUT --raw --count 1 --size 1MiB \
  --p12 ./certs/client.p12 --ca ./certs/server.crt
```

### 8. Establish a sequential baseline

Upload 100 files one at a time. Each file is 10 MiB.

```sh
python3 upload_test.py https://localhost:8443/files/upload \
  --count 100 --size 10MiB --threads 1 \
  --p12 ./certs/client.p12 --ca ./certs/server.crt \
  --field file --form "directory=/testing" \
  --output runs/sequential
```

### 9. Compare concurrent uploads

Keep the file count and size constant. Each worker starts another upload when
its previous request finishes, up to ten simultaneous requests in this example.

```sh
python3 upload_test.py https://localhost:8443/files/upload \
  --count 100 --size 10MiB --threads 10 \
  --p12 ./certs/client.p12 --ca ./certs/server.crt \
  --field file --form "directory=/testing" \
  --output runs/concurrent
```

### 10. Test large files

This run generates 5 GB of data and uploads up to five files at once. Files
stream from disk in chunks of up to 256 KiB. The timeout applies to each
blocking socket operation, so a complete request may take longer than 300 seconds.

```sh
python3 upload_test.py https://localhost:8443/files/upload \
  --count 10 --size 500MB --threads 5 --timeout 300 \
  --p12 ./certs/client.p12 --ca ./certs/server.crt \
  --field file --form "directory=/testing" \
  --output runs/large-files
```

### 11. Monitor Docker during each run

In another Terminal window, start monitoring before launching the test.

```sh
docker stats
```

Watch CPU, memory, network traffic, disk I/O and process count. To follow service
logs, replace `my-container` with the name from `docker ps`.

```sh
docker logs -f my-container
```

### 12. Review the reports

The utility prints the run directory. On macOS, open the default results folder in Finder.

```sh
open runs
```

Each run creates a unique subdirectory under `--output`, such as
`runs/sequential/<run-id>/`. It contains `summary.json`, `uploads.csv` and,
when using `--keep-files`, a `files/` directory. Otherwise, local test files
are removed after uploading.

#### Summary metrics

| JSON field | Meaning |
|---|---|
| `files`, `bytes_per_file` | Attempted file count and individual payload size |
| `succeeded`, `failed` | Completed 2xx responses and failed attempts |
| `statuses` | Counts by HTTP status or no response |
| `generation_seconds` | Time spent preparing files |
| `upload_seconds` | Wall-clock time for the entire upload batch |
| `total_seconds` | Generation plus upload time |
| `attempts_per_second` | All attempts divided by upload time |
| `successful_MiB_per_second` | Successful file payload in MiB divided by upload time |
| `latency_seconds.p50` | Median request duration |
| `latency_seconds.p95`, `latency_seconds.p99` | 95th and 99th percentile request durations |
| `latency_seconds.p100` | Slowest request |

Percentiles use the nearest-rank method across all attempts, including failures.
Each request opens a fresh TLS connection. Timing includes the handshake and
reading the response. A `202 Accepted` response can precede backend completion.
The utility doesn't retry failed requests.

#### Per-file results

Open `uploads.csv` in Excel or Numbers. A blank status means no HTTP status
was received. Example rows with abbreviated filenames follow.

| filename | bytes | status | error | seconds |
|---|---:|---:|---|---:|
| lorem-…-000000.txt | 10485760 | 200 | | 1.82 |
| lorem-…-000001.txt | 10485760 | 200 | | 1.95 |
| lorem-…-000002.txt | 10485760 | 503 | HTTP 503 | 0.32 |

Exit code `0` means all uploads succeeded. Code `1` indicates an upload or
runtime failure. Code `2` indicates a command-line or configuration error.

## Command-line reference

| Argument | Default | Purpose |
|---|---|---|
| `url` | Required | Local HTTPS endpoint |
| `--count` | Required | Number of files |
| `--size` | Required | Size of each file |
| `--threads` | `1` | Maximum concurrent workers |
| `--p12` | None | PKCS#12 client identity |
| `--ca` | System trust | PEM CA bundle or self-signed server certificate |
| `--insecure` | Off | Disable server verification, mutually exclusive with `--ca` |
| `--field` | `file` | Multipart file parameter name |
| `--form` | None | Repeatable multipart text field in `NAME=VALUE` format |
| `--method` | `POST` | `POST` or `PUT` |
| `--raw` | Off | Send plain text without multipart fields |
| `--timeout` | `60` | Socket operation timeout in seconds |
| `--keep-files` | Off | Retain generated files locally |
| `--output` | `runs` | Parent directory for run results |
| `--help` | | Display usage and exit |

### File sizes

Use positive whole bytes or an integer with a unit. Check the unit when
testing an upload limit, especially near 500 MB.

| Size | Bytes |
|---|---:|
| `1KB` | 1,000 |
| `1KiB` | 1,024 |
| `1MB` | 1,000,000 |
| `1MiB` | 1,048,576 |
| `500MB` | 500,000,000 |
| `500MiB` | 524,288,000 |
| `1GB` | 1,000,000,000 |
| `1GiB` | 1,073,741,824 |

## Recommended test progression

Repeat each workload at several thread counts. Keep file size, file count and
server configuration constant within each series.

| Test | Files | Size each | Threads per run | Payload per run |
|---|---:|---:|---|---:|
| Connectivity | 1 | 1 KiB | 1 | 1 KiB |
| Baseline | 100 | 10 MiB | 1 | 1,000 MiB |
| Increasing concurrency | 100 | 10 MiB | 2, 5, 10, 20 | 1,000 MiB |
| Large files | 10 | 500 MB | 1, 5 | 5 GB |

Look for the point where throughput stops increasing while p95 latency,
timeouts or HTTP 5xx errors rise. Check whether memory returns to its usual
level after each run. Use more files for a sustained test when workers would
otherwise process only a few requests each.

The tester and Docker share host resources. Check host utilization before
attributing a bottleneck to the service. Repeated Lorem Ipsum text compresses
well, so results may differ from uploads of compressed media. A hexadecimal
index makes files unique within each run. Very small files may contain only
the index.
