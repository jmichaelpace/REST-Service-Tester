import csv
import json
import shutil
import ssl
import socket
from unittest.mock import patch
from types import SimpleNamespace
import subprocess
import tempfile
import threading
import time
import unittest
from email.parser import BytesParser
from email.policy import default
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import upload_test


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        server = self.server
        with server.lock:
            server.active += 1
            server.peak = max(server.active, server.peak)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.command == "POST":
            headers = f'Content-Type: {self.headers["Content-Type"]}\r\n\r\n'
            message = BytesParser(policy=default).parsebytes(headers.encode() + body)
            *fields, part = message.iter_parts()
            server.forms.append([(f.get_param("name", header="content-disposition"), f.get_content())
                                 for f in fields])
            name = part.get_filename()
            body = part.get_payload(decode=True)
            server.field = part.get_param("name", header="content-disposition")
        else:
            name = self.path.split("/")[-1]
        time.sleep(0.05)
        with server.lock:
            server.files[name] = body
            server.active -= 1
        self.send_response(503 if self.path.startswith("/fail") else 201)
        self.send_header("Content-Length", "4")
        self.end_headers()
        self.wfile.write(b"done")

    do_PUT = do_POST

    def log_message(self, *args):
        pass


class Tests(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(upload_test.parse_size("2MB"), 2000000)
        self.assertEqual(upload_test.parse_size("2MiB"), 2097152)
        with tempfile.TemporaryDirectory() as tmp:
            paths = upload_test.generate(Path(tmp), 32, 2, "tiny")
            self.assertEqual(len({p.read_text() for p in paths}), 32)

    @unittest.skipUnless(shutil.which("openssl"), "requires openssl")
    def test_https(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cert, key = root / "cert.pem", root / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048",
                            "-nodes", "-days", "1", "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=IP:127.0.0.1",
                            "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            bundle = root / "client.p12"
            subprocess.run(["openssl", "pkcs12", "-export", "-in", str(cert),
                            "-inkey", str(key), "-out", str(bundle), "-passout", "stdin"],
                           input=b"test-password\n", check=True, capture_output=True)
            with patch("getpass.getpass", return_value="wrong"), self.assertRaises(ValueError):
                upload_test.load_client_identity(ssl.create_default_context(), bundle)
            server = SimpleNamespace(lock=threading.Lock())

            def receive(sock):
                with tls.wrap_socket(sock, server_side=True) as stream:
                    Receiver(stream, ("127.0.0.1", 0), server)

            def connect(address, timeout, *args):
                client, peer = socket.socketpair()
                client.settimeout(timeout)
                threading.Thread(target=receive, args=(peer,)).start()
                return client

            # Exercise real HTTPS without binding a listening port.
            with (patch("socket.create_connection", connect),
                  patch.object(socket.socket, "setsockopt"),
                  patch("getpass.getpass", return_value="test-password")):
                for workers, route, options, failures in [
                    (1, "/upload", ["--field", "document", "--ca", str(cert)], 0),
                    (3, "/raw/{filename}", ["--raw", "--method", "PUT", "--insecure"], 0),
                    (2, "/fail", ["--ca", str(cert)], 6),
                    (4, "/mtls", ["--ca", str(cert), "--p12", str(bundle),
                                   "--form", "tag=café au lait", "--form", "tag=a=b",
                                   "--form", "note="], 0),
                ]:
                    if route == "/mtls":
                        tls.load_verify_locations(cert)
                        tls.verify_mode = ssl.CERT_REQUIRED
                    server.active = server.peak = 0
                    server.files = {}
                    server.forms = []
                    out = root / str(workers)
                    url = f"https://127.0.0.1{route}"
                    rc = upload_test.main([url, "--threads", str(workers), "--count", "6",
                                           "--size", "300001", "--output", str(out),
                                           "--keep-files", *options])
                    self.assertEqual(rc, int(bool(failures)))
                    run, = out.iterdir()
                    summary = json.loads((run / "summary.json").read_text())
                    self.assertEqual(summary["failed"], failures)
                    with (run / "uploads.csv").open() as f:
                        self.assertEqual(len(list(csv.DictReader(f))), 6)
                    self.assertEqual(server.peak, workers)
                    if route == "/mtls":
                        self.assertEqual(server.forms, [[("tag", "café au lait"), ("tag", "a=b"),
                                                         ("note", "")]] * 6)
                    if workers == 1:
                        self.assertEqual(server.field, "document")
                    self.assertEqual(len(set(server.files.values())), 6)
                    for name, data in server.files.items():
                        self.assertEqual(len(data), 300001)
                        self.assertIn("Lorem ipsum", data.decode("utf-8"))
                        self.assertEqual(data, (run / "files" / name).read_bytes())
