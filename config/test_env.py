from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from config import env


class SecretKeyTests(SimpleTestCase):
    def test_missing_fails(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_SECRET_KEY"):
            env.get_secret_key({})

    def test_blank_fails(self):
        with self.assertRaises(ImproperlyConfigured):
            env.get_secret_key({"DJANGO_SECRET_KEY": "   "})

    def test_value_returned(self):
        self.assertEqual(env.get_secret_key({"DJANGO_SECRET_KEY": "abc"}), "abc")


class DebugTests(SimpleTestCase):
    def test_unset_is_false(self):
        self.assertFalse(env.get_debug({}))

    def test_accepted_values(self):
        for value in ("1", "true", "True", " YES ", "on"):
            self.assertTrue(env.get_debug({"DJANGO_DEBUG": value}), value)
        for value in ("0", "false", "No", "off", ""):
            self.assertFalse(env.get_debug({"DJANGO_DEBUG": value}), value)

    def test_invalid_fails(self):
        with self.assertRaisesMessage(ImproperlyConfigured, "DJANGO_DEBUG"):
            env.get_debug({"DJANGO_DEBUG": "maybe"})


class AllowedHostsTests(SimpleTestCase):
    def test_unset_is_empty(self):
        self.assertEqual(env.get_allowed_hosts({}), [])

    def test_parses_and_strips(self):
        value = "localhost, 127.0.0.1,192.168.1.20 ,.local,[::1],"
        self.assertEqual(
            env.get_allowed_hosts({"DJANGO_ALLOWED_HOSTS": value}),
            ["localhost", "127.0.0.1", "192.168.1.20", ".local", "[::1]"],
        )

    def test_invalid_entries_fail(self):
        for value in ("http://example.com", "host:8000", "a/b", "bad host"):
            with self.assertRaises(ImproperlyConfigured, msg=value):
                env.get_allowed_hosts({"DJANGO_ALLOWED_HOSTS": value})


class PathTests(SimpleTestCase):
    def test_unset_uses_default(self):
        self.assertEqual(env.get_path("X", "/base/db", "/base", {}), Path("/base/db"))
        self.assertEqual(
            env.get_path("X", "/base/db", "/base", {"X": "  "}), Path("/base/db")
        )

    def test_relative_resolves_against_base(self):
        self.assertEqual(
            env.get_path("X", "/d", "/base", {"X": "dev.sqlite3"}),
            Path("/base/dev.sqlite3"),
        )

    def test_absolute_kept(self):
        self.assertEqual(
            env.get_path("X", "/d", "/base", {"X": "/tmp/a.db"}), Path("/tmp/a.db")
        )


class GoogleDriveTests(SimpleTestCase):
    def test_unset_is_unconfigured(self):
        self.assertEqual(
            env.get_google_drive({}),
            {
                "client_id": "",
                "client_secret": "",
                "refresh_token": "",
                "folder_id": "",
            },
        )

    def test_client_only_is_valid(self):
        config = env.get_google_drive(
            {"GOOGLE_OAUTH_CLIENT_ID": "id", "GOOGLE_OAUTH_CLIENT_SECRET": "s"}
        )
        self.assertEqual(config["client_id"], "id")
        self.assertEqual(config["refresh_token"], "")

    def test_all_set_is_valid(self):
        config = env.get_google_drive(
            {
                "GOOGLE_OAUTH_CLIENT_ID": "id",
                "GOOGLE_OAUTH_CLIENT_SECRET": "s",
                "GOOGLE_DRIVE_REFRESH_TOKEN": "t",
                "GOOGLE_DRIVE_FOLDER_ID": "f",
            }
        )
        self.assertEqual(config["folder_id"], "f")

    def test_token_or_folder_without_client_fails(self):
        for extra in (
            {"GOOGLE_DRIVE_REFRESH_TOKEN": "t"},
            {"GOOGLE_DRIVE_FOLDER_ID": "f"},
            {"GOOGLE_DRIVE_FOLDER_ID": "f", "GOOGLE_OAUTH_CLIENT_ID": "id"},
        ):
            with self.assertRaises(ImproperlyConfigured, msg=extra):
                env.get_google_drive(extra)

    def test_error_does_not_leak_secret(self):
        with self.assertRaises(ImproperlyConfigured) as cm:
            env.get_google_drive({"GOOGLE_DRIVE_REFRESH_TOKEN": "supersecret"})
        self.assertNotIn("supersecret", str(cm.exception))


class PhoneBaseUrlTests(SimpleTestCase):
    def test_unset_is_empty(self):
        self.assertEqual(env.get_phone_base_url({}), "")
        self.assertEqual(env.get_phone_base_url({"HEIRLOOM_PHONE_BASE_URL": " "}), "")

    def test_valid_values(self):
        for raw, expected in (
            ("http://192.168.1.20:8000", "http://192.168.1.20:8000"),
            ("https://laptop.local/", "https://laptop.local"),
            ("http://[::1]:8000", "http://[::1]:8000"),
        ):
            self.assertEqual(
                env.get_phone_base_url({"HEIRLOOM_PHONE_BASE_URL": raw}), expected
            )

    def test_invalid_values(self):
        for raw in (
            "192.168.1.20:8000",
            "ftp://192.168.1.20",
            "http://192.168.1.20:8000/app",
            "http://192.168.1.20:99999",
            "http://host?x=1",
            "http://user:pw@host",
            "http://",
        ):
            with self.assertRaises(ImproperlyConfigured, msg=raw):
                env.get_phone_base_url({"HEIRLOOM_PHONE_BASE_URL": raw})
