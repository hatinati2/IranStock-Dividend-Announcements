import unittest
from unittest.mock import Mock

import requests

from dividend_watcher.telegram import TelegramClient, TelegramDeliveryError


class TelegramErrorRedactionTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
