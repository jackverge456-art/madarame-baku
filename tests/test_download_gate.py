import unittest

import config
from cogs.download import site_supported


class DirectMessageTests(unittest.TestCase):
    def test_download_works_in_dms_with_the_prefix(self):
        self.assertTrue(config.dm_command_allowed(f"{config.PREFIX}download https://youtu.be/dQw4w9WgXcQ"))
        self.assertTrue(config.dm_command_allowed(f"{config.PREFIX}Download https://youtu.be/dQw4w9WgXcQ"))

    def test_other_commands_still_need_a_server(self):
        self.assertFalse(config.dm_command_allowed(f"{config.PREFIX}work"))
        self.assertFalse(config.dm_command_allowed(f"{config.PREFIX}slots 100"))

    def test_no_prefix_or_empty_is_refused(self):
        self.assertFalse(config.dm_command_allowed("download https://youtu.be/dQw4w9WgXcQ"))
        self.assertFalse(config.dm_command_allowed(config.PREFIX))
        self.assertFalse(config.dm_command_allowed(""))


class DownloadGateTests(unittest.TestCase):
    """The link check runs offline: it only matches URLs, it never fetches them."""

    def test_refuses_local_and_private_addresses(self):
        for url in ("http://localhost:8765/", "http://127.0.0.1/", "http://192.168.1.5/admin",
                    "http://[::1]/", "http://10.0.0.1/file.mp4"):
            with self.subTest(url=url):
                self.assertFalse(site_supported(url))

    def test_refuses_other_schemes_and_plain_sites(self):
        for url in ("ftp://example.com/video.mp4", "file:///C:/secret.mp4", "javascript:alert(1)",
                    "https://example.com/some/random/page.html", "not a url"):
            with self.subTest(url=url):
                self.assertFalse(site_supported(url))

    def test_accepts_a_supported_site(self):
        self.assertTrue(site_supported("https://www.youtube.com/watch?v=dQw4w9WgXcQ"))
        self.assertTrue(site_supported("https://youtu.be/dQw4w9WgXcQ"))


if __name__ == "__main__":
    unittest.main()
