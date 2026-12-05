"""로그인 횟수 제한에 쓰는 접속 주소 (12/04 재검증 L8, 12/05 수정).

예전: 사설 IP 에서 온 요청이면 X-Real-IP 헤더를 그대로 믿어, 사내망 PC 가 헤더만 바꿔 (이메일+IP) 제한을 피할 수 있었다.
지금: TRUSTED_PROXY_IPS 로 정한 프록시만 믿는다. 정하지 않았으면 도커 안에서만 사설 IP(= nginx 컨테이너)를 믿는다.
"""
import ipaddress
from types import SimpleNamespace

import pytest

from routes.auth import login_routes


def _request(peer: str, real_ip: str = "", forwarded: str = ""):
    headers = {"x-real-ip": real_ip, "x-forwarded-for": forwarded}
    return SimpleNamespace(client=SimpleNamespace(host=peer), headers={k: v for k, v in headers.items() if v})


@pytest.fixture
def setting(monkeypatch):
    def apply(trusted: str = "", docker: bool = False):
        monkeypatch.setenv("TRUSTED_PROXY_IPS", trusted)
        monkeypatch.setattr(login_routes, "_TRUSTED_PROXIES", login_routes._trusted_proxy_networks())
        monkeypatch.setattr(login_routes, "_IN_DOCKER", docker)
    return apply


def test_outside_docker_lan_pc_cannot_fake_its_address(setting):
    setting(docker=False)
    assert login_routes.client_ip(_request("192.168.0.25", real_ip="10.9.9.9")) == "192.168.0.25"
    assert login_routes.client_ip(_request("192.168.0.25", forwarded="10.9.9.9")) == "192.168.0.25"
    assert login_routes.client_ip(_request("127.0.0.1", real_ip="10.9.9.9")) == "127.0.0.1"
    assert login_routes.client_ip(_request("8.8.8.8", real_ip="10.9.9.9")) == "8.8.8.8"


def test_in_docker_nginx_header_is_used(setting):
    setting(docker=True)
    assert login_routes.client_ip(_request("172.18.0.5", real_ip="203.0.113.7")) == "203.0.113.7"
    assert login_routes.client_ip(_request("172.18.0.5", forwarded="203.0.113.8, 172.18.0.5")) == "203.0.113.8"
    assert login_routes.client_ip(_request("172.18.0.5")) == "172.18.0.5"
    # 공인 IP 에서 직접 붙인 헤더는 도커여도 믿지 않는다
    assert login_routes.client_ip(_request("8.8.8.8", real_ip="10.9.9.9")) == "8.8.8.8"


def test_explicit_trusted_proxy_list(setting):
    setting(trusted="10.0.0.2, 172.20.0.0/16, 잘못된값", docker=True)
    assert login_routes._TRUSTED_PROXIES == [ipaddress.ip_network("10.0.0.2/32"), ipaddress.ip_network("172.20.0.0/16")]
    assert login_routes.client_ip(_request("10.0.0.2", real_ip="203.0.113.7")) == "203.0.113.7"
    assert login_routes.client_ip(_request("172.20.3.4", real_ip="203.0.113.9")) == "203.0.113.9"
    # 목록을 정하면 도커의 다른 사설 IP 도 믿지 않는다
    assert login_routes.client_ip(_request("172.18.0.5", real_ip="203.0.113.7")) == "172.18.0.5"
