"""The local HTTPS proxy, with its certificate in a temp folder and only
local sockets. Also the TLS helpers the services test loads with
``_load_mirror``."""
import http.server
import os
import socket
import ssl
import tempfile
import threading
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from cryptography import x509

from gui.tests import _load_mirror
from plugins.projects.utils import tls_proxy

fx = _load_mirror('plugins.projects.utils.vcs')


@contextmanager
def _temp_certs():
    """Make the proxy keep its certificate in a temp app folder, and yield
    that folder's ``certs`` path."""
    folder = tempfile.mkdtemp(prefix='zz_certs_')
    try:
        with fx._patched(tls_proxy, get_application_path=lambda: folder):
            yield Path(folder) / 'certs'
    finally:
        fx._remove(folder)


def _tls_connect(port, cafile, host='127.0.0.1'):
    """A TLS connection to the local ``port``, trusting only ``cafile``."""
    context = ssl.create_default_context(cafile=str(cafile))
    sock = socket.create_connection(('127.0.0.1', port), timeout=5)
    return context.wrap_socket(sock, server_hostname=host)


def _read_all(conn):
    """Everything ``conn`` sends until it closes."""
    chunks = []
    while True:
        try:
            data = conn.recv(65536)
        except (ssl.SSLError, ConnectionError):
            break
        if not data:
            break
        chunks.append(data)
    return b''.join(chunks)


def _https_get(port, cafile, path='/'):
    """The raw response to a GET of ``path`` over HTTPS."""
    with _tls_connect(port, cafile) as conn:
        conn.sendall(f'GET {path} HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\n\r\n'
                     .encode())
        return _read_all(conn).decode(errors='replace')


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@contextmanager
def _http_server(folder):
    """Serve ``folder`` over plain HTTP on a thread, yielding its port."""
    server = http.server.ThreadingHTTPServer(
        ('127.0.0.1', 0), partial(_QuietHandler, directory=str(folder)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@contextmanager
def _echo_server():
    """A port answering one connection's first bytes with ``echo:`` and
    them, then hanging up."""
    listener = socket.socket()
    listener.bind(('127.0.0.1', 0))
    listener.listen()
    listener.settimeout(10)

    def serve():
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            conn.sendall(b'echo:' + conn.recv(1024))

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield listener.getsockname()[1]
    finally:
        listener.close()


@contextmanager
def _proxy(ui, port, target_port):
    server = fx._run(tls_proxy.serve_https(port, target_port))
    try:
        yield server
    finally:
        ui.run_on_main(server.close)


def test_tls_proxy(main, ui):
    with ui.feature('Plugins/projects/TLS proxy'):
        folder = Path(tempfile.mkdtemp(prefix='zz_site_'))
        try:
            (folder / 'index.html').write_text('<h1>ZZ over TLS</h1>\n')
            with _temp_certs() as certs, _http_server(folder) as http_port:
                port = tls_proxy.free_port()
                with _proxy(ui, port, http_port):
                    response = _https_get(port, certs / 'localhost.pem')
            status = response.partition('\r\n')[0]
            assert ' 200 ' in status, f"The proxied GET failed: {status!r}"
            assert 'ZZ over TLS' in response, response
        finally:
            fx._remove(folder)

    with ui.feature('Plugins/projects/TLS proxy/certificate'):
        with _temp_certs() as certs:
            assert not certs.exists()
            cert, key = tls_proxy.local_certificate()
            assert (cert, key) == (str(certs / 'localhost.pem'),
                                   str(certs / 'localhost-key.pem'))
            pem = Path(cert).read_bytes()
            loaded = x509.load_pem_x509_certificate(pem)
            san = loaded.extensions.get_extension_for_class(
                x509.SubjectAlternativeName).value
            assert san.get_values_for_type(x509.DNSName) == ['localhost']
            assert [str(ip) for ip in san.get_values_for_type(
                x509.IPAddress)] == ['127.0.0.1']
            assert loaded.subject == loaded.issuer, "It isn't self-signed"

            assert tls_proxy.local_certificate() == (cert, key)
            assert Path(cert).read_bytes() == pem, "It wasn't reused"

            os.remove(key)
            tls_proxy.local_certificate()
            assert Path(key).is_file(), "A missing key wasn't made again"
            assert Path(cert).read_bytes() != pem

    with ui.feature('Plugins/projects/TLS proxy/forwarding'):
        with _temp_certs() as certs:
            cafile = certs / 'localhost.pem'
            payload = b'ping \x00\xff\r\n raw'
            with _echo_server() as target, _proxy(
                    ui, tls_proxy.free_port(), target) as server:
                port = server.sockets[0].getsockname()[1]
                with _tls_connect(port, cafile, host='localhost') as conn:
                    conn.sendall(payload)
                    assert _read_all(conn) == b'echo:' + payload, (
                        "The bytes weren't forwarded unchanged")

            closed = tls_proxy.free_port()
            with _proxy(ui, tls_proxy.free_port(), closed) as server:
                port = server.sockets[0].getsockname()[1]
                with _tls_connect(port, cafile) as conn:
                    assert _read_all(conn) == b'', (
                        "The connection stayed open with nothing to forward to")

    with ui.feature('Plugins/projects/TLS proxy/free_port()'):
        port = tls_proxy.free_port()
        assert isinstance(port, int) and 0 < port < 65536, port
        with socket.socket() as sock:
            assert sock.connect_ex(('127.0.0.1', port)) != 0, (
                f"Something is listening on {port}")
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', port))
