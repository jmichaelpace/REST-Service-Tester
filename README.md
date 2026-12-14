# REST upload load tester

Run with Python 3.10+ on the Docker host. No pip packages are required.
Publish the service's HTTPS port to loopback. Substitute the published port,
route and PEM certificate in these examples. The certificate must match the
hostname or IP in the URL. Use --insecure in place of --ca only for local
tests where server identity verification can be skipped.

## Compare sequential and concurrent uploads

Start small and verify the destination has space. Both commands actually upload
files and the tester never removes anything from the server.

```sh
python3 upload_test.py https://localhost:8443/upload --ca server.crt --count 10 --size 1MiB
python3 upload_test.py https://localhost:8443/upload --ca server.crt --count 10 --size 1MiB --threads 4
```

Each request posts one multipart file under the field "file". Change the name
with --field document. Repeat --form NAME=VALUE to send additional UTF-8
text fields with every file. Quote values containing spaces. Repeated names,
empty values and embedded equals signs are supported.

```sh
python3 upload_test.py https://localhost:8443/upload --ca server.crt --count 10 --size 1MiB \
  --form 'directory=load tests' --form 'overwrite=true'
```

The --raw option cannot be combined with --form. For a raw text PUT with a unique path per file, use

```sh
python3 upload_test.py 'https://localhost:8443/files/{filename}' --method PUT --raw --ca server.crt --count 10 --size 1MiB --threads 4
```

Only localhost, 127.0.0.1 and [::1] are accepted. Redirects are never followed.
## Mutual TLS with a .p12 client certificate

Install OpenSSL on PATH for this option. Supply a PKCS#12 file containing
your client certificate and matching private key. Keep --ca for the server's
PEM trust certificate. Omit --ca if your system already trusts the server.

```sh
python3 upload_test.py https://localhost:8443/upload --p12 ./certs/client.p12 --ca ./certs/server.crt --count 1 --size 1KiB
```

Enter the bundle password once at the hidden prompt, or press Enter for an
empty password. An encrypted temporary key is removed before generation.
All workers share the loaded client identity.

 Run python3 upload_test.py --help for options.

## Workload and reports

All files are generated before uploads start. Allow count × size in free disk
space. Sizes are whole bytes or integer units (MB = 1,000,000 bytes, MiB =
1,048,576 bytes). Files have repeated highly compressible Lorem Ipsum text and
a unique hexadecimal index. Tiny files may contain only the index. Requests
stream in chunks up to 256 KiB. Add --keep-files to retain the input files.

Each run creates a unique directory under runs/ or --output DIR.

- summary.json records configuration, status counts, generation and upload wall
  times, total time, attempts/s, successful payload MiB/s and nearest-rank
  latency percentiles across all attempts. p100 is the maximum.
- uploads.csv lists filename, payload bytes, HTTP status, error and seconds per
  attempt. A blank status means no HTTP status was received.

Each worker starts another request when free. Each request opens a fresh TLS
connection. Times include handshake and response reading. The default --timeout
is 60 seconds per blocking socket operation. There are no retries. Exit code 0
means all responses completed with 2xx. A 202 may precede backend processing.
Exit code 1 indicates upload or runtime failures and 2 indicates invalid arguments.

To estimate capacity, repeat equal workloads at 1, 2, 4 and 8 threads with many
more files than workers. Compare throughput, p95 and failures. Watch Docker and
host resource use because the generator and server share the same machine.

## Tests

Run python3 -m unittest -bv with OpenSSL 1.1.1+ available on PATH. Tests use
temporary certificates and local socket pairs, without Docker or a listening port.
