import unittest

from cogs.download import site_supported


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
