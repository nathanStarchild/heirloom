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
