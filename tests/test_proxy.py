import base64
import json
import unittest
from unittest.mock import Mock, patch

import requests

from dividend_watcher.proxy import parse_telegram_proxy
from dividend_watcher.telegram import TelegramClient, TelegramDeliveryError


class TelegramProxyParsingTests(unittest.TestCase):
    def test_direct_and_http_socks_proxies(self):
        self.assertEqual(parse_telegram_proxy("")["kind"], "direct")
        parsed = parse_telegram_proxy("http://proxy.example:8080")
        self.assertEqual(parsed["kind"], "http")
        self.assertEqual(parsed["url"], "http://proxy.example:8080")

        parsed = parse_telegram_proxy("socks5h://user:pass@proxy.example:1080")
        self.assertEqual(parsed["kind"], "http")
        self.assertTrue(parsed["url"].startswith("socks5h://"))

    def test_telegram_socks_link(self):
        parsed = parse_telegram_proxy(
            "https://t.me/socks?server=proxy.example&port=1080&user=u&pass=p"
        )
        self.assertEqual(parsed["kind"], "http")
        self.assertTrue(parsed["url"].startswith("socks5h://"))

    def test_vless_vmess_trojan_shadowsocks_tuic_and_hysteria2(self):
        links = [
            "vless://11111111-1111-4111-8111-111111111111@proxy.example:443?security=tls&sni=cdn.example&type=ws&host=cdn.example&path=%2Ftelegram",
            "trojan://password@proxy.example:443?sni=cdn.example&type=ws&host=cdn.example&path=%2Ftelegram",
            "ss://chacha20-ietf-poly1305:password@proxy.example:8388",
            "tuic://11111111-1111-4111-8111-111111111111:password@proxy.example:443?sni=cdn.example",
            "hysteria2://password@proxy.example:443?sni=cdn.example",
        ]
        for link in links:
            with self.subTest(scheme=link.split(":", 1)[0]):
                parsed = parse_telegram_proxy(link)
                self.assertEqual(parsed["kind"], "singbox")
                self.assertEqual(parsed["outbound"]["tag"], "proxy-out")

        vmess_data = {
            "add": "proxy.example",
            "port": "443",
            "id": "11111111-1111-4111-8111-111111111111",
            "net": "ws",
            "tls": "tls",
            "host": "cdn.example",
            "path": "/telegram",
        }
        encoded = base64.b64encode(json.dumps(vmess_data).encode()).decode()
        parsed = parse_telegram_proxy("vmess://" + encoded)
        self.assertEqual(parsed["kind"], "singbox")
        self.assertEqual(parsed["outbound"]["type"], "vmess")

    def test_vless_xhttp_uses_xray(self):
        parsed = parse_telegram_proxy(
            "vless://11111111-1111-4111-8111-111111111111@proxy.example:443?security=tls&type=xhttp&sni=cdn.example&host=cdn.example&path=%2Ftelegram"
        )
        self.assertEqual(parsed["kind"], "xray")
        self.assertEqual(parsed["protocol"], "VLESS XHTTP")

    def test_mtproxy_link_is_parsed_for_mtproto_transport(self):
        parsed = parse_telegram_proxy(
            "https://t.me/proxy?server=1.2.3.4&port=443&secret=abcdef0123456789"
        )
        self.assertEqual(parsed["kind"], "mtproto")
        self.assertEqual(parsed["server"], "1.2.3.4")
        self.assertEqual(parsed["port"], 443)


class TelegramClientProxyTests(unittest.TestCase):
    def test_requests_transport_uses_configured_socks_proxy(self):
        response = Mock()
        response.ok = True
        response.status_code = 200
        response.json.return_value = {"ok": True}
        session = Mock()
        session.post.return_value = response
        client = TelegramClient(
            "123456:SECRET_BOT_TOKEN",
            "@channel",
            telegram_proxy="socks5h://user:pass@proxy.example:1080",
            session=session,
        )
        client.send_text("test")
        self.assertEqual(
            session.post.call_args.kwargs["proxies"],
            {
                "http": "socks5h://user:pass@proxy.example:1080",
                "https": "socks5h://user:pass@proxy.example:1080",
            },
        )
        client.close()

    def test_singbox_and_xray_proxy_links_start_private_local_bridges(self):
        for link, kind in [
            ("vless://11111111-1111-4111-8111-111111111111@proxy.example:443?security=tls&type=ws", "singbox"),
            ("vless://11111111-1111-4111-8111-111111111111@proxy.example:443?security=tls&type=xhttp", "xray"),
        ]:
            with self.subTest(kind=kind):
                response = Mock()
                response.ok = True
                response.status_code = 200
                response.json.return_value = {"ok": True}
                session = Mock()
                session.post.return_value = response
                with patch("dividend_watcher.telegram.TelegramProxyManager") as manager_class:
                    manager = manager_class.return_value
                    manager.start.return_value = "socks5h://127.0.0.1:23456"
                    client = TelegramClient(
                        "123456:SECRET_BOT_TOKEN",
                        "@channel",
                        telegram_proxy=link,
                        session=session,
                    )
                    manager.start.assert_called_once()
                    client.send_text("test")
                    self.assertEqual(
                        session.post.call_args.kwargs["proxies"]["https"],
                        "socks5h://127.0.0.1:23456",
                    )
                    client.close()
                    manager.close.assert_called_once()

    def test_mtproxy_requires_api_id_and_hash(self):
        with self.assertRaises(TelegramDeliveryError):
            TelegramClient(
                "123456:SECRET_BOT_TOKEN",
                "@channel",
                telegram_proxy="https://t.me/proxy?server=1.2.3.4&port=443&secret=abcdef0123456789",
            )

    def test_connection_error_does_not_expose_bot_token(self):
        token = "123456:SECRET_BOT_TOKEN"
        session = Mock()
        session.post.side_effect = requests.ConnectionError(
            f"HTTPSConnectionPool(host='api.telegram.org'): "
            f"URL https://api.telegram.org/bot{token}/sendPhoto"
        )
        client = TelegramClient(token, "@example", session=session)

        with self.assertRaises(TelegramDeliveryError) as caught:
            client.send_text("test")

        self.assertNotIn(token, str(caught.exception))
        self.assertIn("ConnectionError", str(caught.exception))
        client.close()


if __name__ == "__main__":
    unittest.main()
