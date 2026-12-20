"""宣传配音的公网 HTTPS 地址限制，不访问实际配音接口。"""

import base64
import importlib.util
import json
import socket
from pathlib import Path

import pytest


@pytest.fixture
def audio():
    path = Path(__file__).resolve().parents[1] / "docs" / "promo" / "make_audio.py"
    spec = importlib.util.spec_from_file_location("promo_audio", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _resolved(*addresses):
    return [
        (socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM,
         socket.IPPROTO_TCP, "", (address, 443))
        for address in addresses
    ]


@pytest.mark.parametrize("url", [
    "http://tts.example.com/v1/chat/completions",
    "file:///etc/passwd",
    "https://user:password@tts.example.com/",
    "https://tts.example.com/#fragment",
    "https://tts.example.com/\r\nX-Test: injected",
    "https://[fe80::1%25eth0]/",
    "https:///missing-host",
    "https://tts.example.com:invalid/",
    None,
])
def test_invalid_tts_urls_fail_before_dns(audio, monkeypatch, url):
    def unexpected(*args, **kwargs):
        pytest.fail("无效地址不应触发 DNS 或连接")

    monkeypatch.setattr(audio.socket, "getaddrinfo", unexpected)
    with pytest.raises((ValueError, TypeError)):
        audio._mimo_target(url)


@pytest.mark.parametrize("addresses", [
    ("127.0.0.1",),
    ("10.0.0.1",),
    ("169.254.169.254",),
    ("100.64.0.1",),
    ("192.0.2.1",),
    ("224.0.0.1",),
    ("::1",),
    ("fc00::1",),
    ("::ffff:127.0.0.1",),
    ("93.184.216.34", "10.0.0.1"),
    (),
])
def test_nonpublic_or_mixed_dns_is_rejected(audio, monkeypatch, addresses):
    monkeypatch.setattr(audio.socket, "getaddrinfo", lambda *args, **kwargs: _resolved(*addresses))
    with pytest.raises(ValueError):
        audio._mimo_target("https://tts.example.com/v1/chat/completions")


def test_public_target_retains_hostname_path_and_selected_address(audio, monkeypatch):
    calls = []

    def resolve(host, port, **kwargs):
        calls.append((host, port, kwargs))
        return _resolved("93.184.216.34", "2606:4700:4700::1111")

    monkeypatch.setattr(audio.socket, "getaddrinfo", resolve)
    assert audio._mimo_target("https://tts.example.com:8443/v1/chat/completions?mode=tts") == (
        "tts.example.com", 8443, "/v1/chat/completions?mode=tts", "93.184.216.34"
    )
    assert calls == [("tts.example.com", 8443, {"type": socket.SOCK_STREAM})]


def test_connection_uses_validated_ip_with_original_tls_hostname(audio, monkeypatch):
    calls = []
    raw_socket = object()
    wrapped_socket = object()

    context = audio.ssl.create_default_context()

    def wrap_socket(sock, *, server_hostname):
        calls.append((sock, server_hostname))
        return wrapped_socket

    def connect(address, timeout):
        calls.append((address, timeout))
        return raw_socket

    monkeypatch.setattr(context, "wrap_socket", wrap_socket)
    monkeypatch.setattr(audio.ssl, "create_default_context", lambda: context)
    monkeypatch.setattr(audio.socket, "create_connection", connect)
    connection = audio._PinnedHTTPSConnection("tts.example.com", 443, "93.184.216.34")
    connection.connect()
    assert calls == [(("93.184.216.34", 443), 120), (raw_socket, "tts.example.com")]
    assert connection.sock is wrapped_socket


def test_tls_failure_closes_raw_socket(audio, monkeypatch):
    closed = []

    class Socket:
        def close(self):
            closed.append(True)

    context = audio.ssl.create_default_context()

    def wrap_socket(sock, *, server_hostname):
        raise audio.ssl.SSLError("certificate verify failed")

    monkeypatch.setattr(context, "wrap_socket", wrap_socket)
    monkeypatch.setattr(audio.ssl, "create_default_context", lambda: context)
    monkeypatch.setattr(audio.socket, "create_connection", lambda *args: Socket())
    connection = audio._PinnedHTTPSConnection("tts.example.com", 443, "93.184.216.34")
    with pytest.raises(audio.ssl.SSLError):
        connection.connect()
    assert closed == [True]


@pytest.mark.parametrize("status", [200, 302, 307, 500])
def test_tts_response_rejects_redirects_and_preserves_success(audio, monkeypatch, tmp_path, status):
    sent = []
    closed = []

    class Response:
        def read(self):
            assert status == 200, "非成功响应不应读取为音频"
            return json.dumps({"choices": [{"message": {"audio": {
                "data": base64.b64encode(b"test-wave").decode("ascii")
            }}}]}).encode("utf-8")

    Response.status = status

    class Connection:
        def __init__(self, host, port, address):
            assert (host, port, address) == ("tts.example.com", 443, "93.184.216.34")

        def request(self, method, target, *, body, headers):
            sent.append((method, target, json.loads(body), headers))

        def getresponse(self):
            return Response()

        def close(self):
            closed.append(True)

    monkeypatch.setattr(audio.socket, "getaddrinfo", lambda *args, **kwargs: _resolved("93.184.216.34"))
    monkeypatch.setattr(audio, "_PinnedHTTPSConnection", Connection)
    output = tmp_path / "scene.wav"
    conf = {"url": "https://tts.example.com/v1/chat/completions", "key": "test-only"}
    if status == 200:
        audio._mimo_tts("测试配音", output, conf)
        assert output.read_bytes() == b"test-wave"
    else:
        with pytest.raises(ValueError, match=f"HTTP {status}"):
            audio._mimo_tts("测试配音", output, conf)
        assert not output.exists()
    assert len(sent) == 1
    assert sent[0][:2] == ("POST", "/v1/chat/completions")
    assert sent[0][2]["messages"][-1]["content"] == "测试配音"
    assert sent[0][3]["Authorization"] == "Bearer test-only"
    assert closed == [True]
