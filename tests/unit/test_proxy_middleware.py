from personal_ai_os.api.middleware import _forwarded_value, _split_host_port


def test_forwarded_value_uses_last_trusted_proxy_hop() -> None:
    assert _forwarded_value("http,https", trusted_proxy_count=1) == "https"
    assert _forwarded_value("http,https", trusted_proxy_count=2) == "http"


def test_forwarded_value_requires_enough_proxy_hops() -> None:
    assert _forwarded_value("https", trusted_proxy_count=2) is None


def test_split_host_port_supports_host_and_ipv6() -> None:
    assert _split_host_port("core.example.com:8443") == ("core.example.com", 8443)
    assert _split_host_port("[::1]:8443") == ("::1", 8443)
