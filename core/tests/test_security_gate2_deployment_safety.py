"""Security Gate 2: deployment safety (audit run-1, fingerprint config/settings.py:SECRET_KEY:hardcoded-insecure-fallback).

Production must not start with a missing, blank or committed-fallback secret key, and an
unrecognised value for a transport-security flag or a malformed proxy list must stop startup
instead of silently weakening it. Debug and test runs are unchanged.

Every key and address here is a made-up test value.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test import SimpleTestCase

from config.deployment_safety import (
    check_secret_key,
    parse_flag,
    parse_seconds,
    parse_trusted_proxies,
    resolve_https,
)

STRONG_KEY = "Zx9-test-only-0123456789-abcdefghijklmnopqrstuvwxyz-ABCDEFGHIJ"
COMMITTED_STYLE_KEY = "django-insecure-" + "a1b2c3d4" * 6
BASE_DIR = Path(settings.BASE_DIR)


class SecretKeyRuleTests(SimpleTestCase):
    def test_production_refuses_a_missing_blank_or_insecure_key(self):
        for label, key in {
            "committed-style django-insecure- key": COMMITTED_STYLE_KEY,
            "blank": "",
            "whitespace only": "   ",
        }.items():
            with self.subTest(label):
                with self.assertRaises(ImproperlyConfigured):
                    check_secret_key(key, debug=False, testing=False)

    def test_the_error_names_the_variable_and_never_echoes_the_key(self):
        with self.assertRaises(ImproperlyConfigured) as caught:
            check_secret_key(COMMITTED_STYLE_KEY, debug=False, testing=False)
        message = str(caught.exception)
        self.assertIn("DJANGO_SECRET_KEY", message)
        self.assertNotIn(COMMITTED_STYLE_KEY, message)
        self.assertNotIn("a1b2c3d4", message)

    def test_a_real_looking_key_is_accepted(self):
        check_secret_key(STRONG_KEY, debug=False, testing=False)

    def test_debug_and_test_runs_keep_working_without_a_real_key(self):
        check_secret_key(COMMITTED_STYLE_KEY, debug=True, testing=False)
        check_secret_key("", debug=True, testing=False)
        check_secret_key(COMMITTED_STYLE_KEY, debug=False, testing=True)


class FlagParsingTests(SimpleTestCase):
    def test_recognised_spellings(self):
        for raw in ("True", "true", "TRUE", " 1 ", "yes", "on"):
            with self.subTest(raw):
                self.assertTrue(parse_flag("DJANGO_HTTPS", raw))
        for raw in ("False", "false", "FALSE", " 0 ", "no", "off"):
            with self.subTest(raw):
                self.assertFalse(parse_flag("DJANGO_HTTPS", raw, default=True))

    def test_blank_counts_as_unset_and_uses_the_default(self):
        for raw in ("", "   "):
            with self.subTest(repr(raw)):
                self.assertTrue(parse_flag("EMAIL_USE_TLS", raw, default=True))
                self.assertFalse(parse_flag("DJANGO_HSTS_PRELOAD", raw, default=False))

    def test_unset_uses_the_default(self):
        self.assertFalse(parse_flag("DJANGO_HTTPS", None))
        self.assertTrue(parse_flag("EMAIL_USE_TLS", None, default=True))

    def test_an_unrecognised_value_stops_startup_and_names_the_variable(self):
        for raw in ("ture", "enabled", "2", "tru e"):
            with self.subTest(raw):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    parse_flag("DJANGO_HTTPS", raw)
                self.assertIn("DJANGO_HTTPS", str(caught.exception))


class SecondsParsingTests(SimpleTestCase):
    def test_unset_and_blank_use_the_default(self):
        self.assertEqual(parse_seconds("DB_STATEMENT_TIMEOUT", None, 20), 20)
        self.assertEqual(parse_seconds("DB_STATEMENT_TIMEOUT", "", 20), 20)
        self.assertEqual(parse_seconds("DB_STATEMENT_TIMEOUT", "   ", 20), 20)

    def test_whole_numbers_are_accepted_and_zero_means_no_limit(self):
        self.assertEqual(parse_seconds("X", "0", 20), 0)
        self.assertEqual(parse_seconds("X", " 7 ", 20), 7)
        self.assertEqual(parse_seconds("X", "30", 20), 30)
        self.assertEqual(parse_seconds("X", "2147483", 20), 2147483)

    def test_bad_values_stop_startup_naming_the_variable_without_echoing_it(self):
        for raw in ("-1", "1.5", "abc", "2147484", "9" * 5000):
            with self.subTest(raw[:10]):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    parse_seconds("DB_STATEMENT_TIMEOUT", raw, 20)
                self.assertIn("DB_STATEMENT_TIMEOUT", str(caught.exception))
                self.assertNotIn(raw, str(caught.exception))


class HttpsResolutionTests(SimpleTestCase):
    """HTTPS must never be silently lost in production."""

    def test_production_defaults_to_https_when_unset_or_blank(self):
        for raw in (None, "", "   "):
            with self.subTest(repr(raw)):
                self.assertTrue(resolve_https(raw, debug=False, testing=False))

    def test_production_accepts_an_explicit_true(self):
        for raw in ("True", "true", "1", "yes", "on"):
            with self.subTest(raw):
                self.assertTrue(resolve_https(raw, debug=False, testing=False))

    def test_production_refuses_an_explicit_false_and_names_the_variable(self):
        for raw in ("False", "false", "0", "no", "off"):
            with self.subTest(raw):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    resolve_https(raw, debug=False, testing=False)
                self.assertIn("DJANGO_HTTPS", str(caught.exception))

    def test_production_refuses_a_mistyped_value_and_names_the_variable(self):
        for raw in ("ture", "enabled", "2"):
            with self.subTest(raw):
                with self.assertRaises(ImproperlyConfigured) as caught:
                    resolve_https(raw, debug=False, testing=False)
                self.assertIn("DJANGO_HTTPS", str(caught.exception))
                self.assertNotIn(raw, str(caught.exception).replace("DJANGO_HTTPS", ""))

    def test_debug_and_test_runs_keep_the_plain_http_default(self):
        for flags in ({"debug": True, "testing": False}, {"debug": False, "testing": True}):
            with self.subTest(flags):
                self.assertFalse(resolve_https(None, **flags))
                self.assertFalse(resolve_https("False", **flags))
                self.assertTrue(resolve_https("True", **flags))


class TrustedProxyParsingTests(SimpleTestCase):
    def test_valid_entries_are_kept_in_order(self):
        self.assertEqual(
            parse_trusted_proxies("10.0.0.0/8, 192.0.2.7 ,2001:db8::/32"),
            ["10.0.0.0/8", "192.0.2.7", "2001:db8::/32"],
        )

    def test_empty_means_no_trusted_proxy(self):
        self.assertEqual(parse_trusted_proxies(""), [])
        self.assertEqual(parse_trusted_proxies(" , "), [])

    def test_a_malformed_entry_stops_startup_without_echoing_it(self):
        with self.assertRaises(ImproperlyConfigured) as caught:
            parse_trusted_proxies("10.0.0.0/8, not-an-address")
        message = str(caught.exception)
        self.assertIn("DJANGO_TRUSTED_PROXIES", message)
        self.assertNotIn("not-an-address", message)


class SettingsImportTests(SimpleTestCase):
    """Importing config.settings in a clean process, the way gunicorn or manage.py does."""

    @staticmethod
    def run_python(code, **env):
        clean = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("DJANGO_", "DB_", "EMAIL_", "PORTAL_"))
        }
        clean.update(env)
        return subprocess.run(
            [sys.executable, "-c", code], cwd=BASE_DIR, env=clean,
            capture_output=True, text=True, timeout=120,
        )

    def load_settings(self, **env):
        code = "import sys; sys.argv = ['manage.py', 'runserver']; import config.settings"
        return self.run_python(code, **env)

    def read_settings(self, names, **env):
        """Import settings in a clean process and return the named values, or the failed result."""
        code = (
            "import sys; sys.argv = ['manage.py', 'runserver']; import config.settings as s; "
            f"print(repr([getattr(s, n, None) for n in {list(names)!r}]))"
        )
        result = self.run_python(code, **env)
        if result.returncode != 0:
            return None, result
        return eval(result.stdout.strip().splitlines()[-1]), result  # noqa: S307 - our own repr

    TRANSPORT = ("HTTPS", "SESSION_COOKIE_SECURE", "CSRF_COOKIE_SECURE", "SECURE_SSL_REDIRECT",
                 "SECURE_HSTS_SECONDS", "SECURE_HSTS_PRELOAD")

    def test_production_without_djangohttps_defaults_to_full_https_protection(self):
        values, result = self.read_settings(self.TRANSPORT, DJANGO_SECRET_KEY=STRONG_KEY)
        self.assertEqual(values, [True, True, True, True, 31536000, False], result.stderr)

    def test_production_with_a_blank_djangohttps_defaults_to_https(self):
        values, result = self.read_settings(self.TRANSPORT, DJANGO_SECRET_KEY=STRONG_KEY,
                                            DJANGO_HTTPS="")
        self.assertEqual(values[:4], [True, True, True, True], result.stderr)

    def test_production_with_djangohttps_false_does_not_start(self):
        for raw in ("False", "false", "0", "off"):
            with self.subTest(raw):
                values, result = self.read_settings(self.TRANSPORT, DJANGO_SECRET_KEY=STRONG_KEY,
                                                    DJANGO_HTTPS=raw)
                self.assertIsNone(values)
                self.assertIn("DJANGO_HTTPS", result.stderr)

    def test_debug_keeps_plain_http_for_local_development(self):
        values, result = self.read_settings(self.TRANSPORT, DJANGO_DEBUG="True")
        self.assertEqual(values, [False, False, False, False, 0, False], result.stderr)
        values, result = self.read_settings(self.TRANSPORT, DJANGO_DEBUG="True",
                                            DJANGO_HTTPS="False")
        self.assertEqual(values[0], False, result.stderr)

    def test_the_ci_environment_starts(self):
        """CI sets a placeholder key and DEBUG False, and nothing else."""
        values, result = self.read_settings(
            self.TRANSPORT, DJANGO_SECRET_KEY="ci-only-not-a-real-secret", DJANGO_DEBUG="False"
        )
        self.assertIsNotNone(values, result.stderr)

    def test_hsts_preload_stays_optional_and_false_is_valid(self):
        for raw, expected in ((None, False), ("False", False), ("false", False),
                              ("True", True)):
            with self.subTest(repr(raw)):
                env = {"DJANGO_SECRET_KEY": STRONG_KEY}
                if raw is not None:
                    env["DJANGO_HSTS_PRELOAD"] = raw
                values, result = self.read_settings(self.TRANSPORT, **env)
                self.assertEqual(values[5], expected, result.stderr)

    def test_a_mistyped_hsts_preload_flag_does_not_start(self):
        values, result = self.read_settings(self.TRANSPORT, DJANGO_SECRET_KEY=STRONG_KEY,
                                            DJANGO_HSTS_PRELOAD="tru")
        self.assertIsNone(values)
        self.assertIn("DJANGO_HSTS_PRELOAD", result.stderr)

    def test_a_staging_style_configuration_starts_with_everything_enabled(self):
        values, result = self.read_settings(
            self.TRANSPORT + ("SECURE_PROXY_SSL_HEADER", "TRUSTED_PROXIES", "ALLOWED_HOSTS"),
            DJANGO_SECRET_KEY=STRONG_KEY, DJANGO_HTTPS="True",
            DJANGO_TRUSTED_PROXIES="100.64.0.0/10", DJANGO_ALLOWED_HOSTS="erp.school.example",
        )
        self.assertEqual(
            values,
            [True, True, True, True, 31536000, False,
             ("HTTP_X_FORWARDED_PROTO", "https"), ["100.64.0.0/10"], ["erp.school.example"]],
            result.stderr,
        )

    def test_production_without_a_secret_key_does_not_start(self):
        result = self.load_settings()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_SECRET_KEY", result.stderr)

    def test_production_with_the_committed_fallback_style_key_does_not_start(self):
        result = self.load_settings(DJANGO_SECRET_KEY=COMMITTED_STYLE_KEY)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(COMMITTED_STYLE_KEY, result.stderr + result.stdout)

    def test_production_with_a_real_key_starts(self):
        result = self.load_settings(DJANGO_SECRET_KEY=STRONG_KEY)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_debug_without_a_key_still_starts_for_local_development(self):
        result = self.load_settings(DJANGO_DEBUG="True")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_misspelled_https_flag_does_not_silently_turn_https_off(self):
        result = self.load_settings(DJANGO_SECRET_KEY=STRONG_KEY, DJANGO_HTTPS="ture")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_HTTPS", result.stderr)

    def test_lowercase_true_now_turns_https_on(self):
        code = (
            "import sys; sys.argv = ['manage.py', 'runserver']; import config.settings as s; "
            "print(s.HTTPS, s.SESSION_COOKIE_SECURE, s.SECURE_SSL_REDIRECT)"
        )
        result = self.run_python(code, DJANGO_SECRET_KEY=STRONG_KEY, DJANGO_HTTPS="true")
        self.assertEqual(result.stdout.strip(), "True True True", result.stderr)

    def test_a_malformed_proxy_list_does_not_start(self):
        result = self.load_settings(DJANGO_SECRET_KEY=STRONG_KEY,
                                    DJANGO_TRUSTED_PROXIES="10.0.0.0/8,bad entry")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DJANGO_TRUSTED_PROXIES", result.stderr)

    def test_email_tls_flag_is_parsed_strictly(self):
        result = self.load_settings(DJANGO_SECRET_KEY=STRONG_KEY, EMAIL_HOST="smtp.example.test",
                                    EMAIL_USE_TLS="flase")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("EMAIL_USE_TLS", result.stderr)

    def email_tls(self, **extra):
        env = {"DJANGO_SECRET_KEY": STRONG_KEY, "EMAIL_HOST": "smtp.example.test"}
        env.update(extra)
        return self.read_settings(("EMAIL_USE_TLS",), **env)

    def test_email_tls_defaults_to_on_when_unset(self):
        values, result = self.email_tls()
        self.assertEqual(values, [True], result.stderr)

    def test_email_tls_defaults_to_on_when_blank(self):
        for raw in ("", "   "):
            with self.subTest(repr(raw)):
                values, result = self.email_tls(EMAIL_USE_TLS=raw)
                self.assertEqual(values, [True], result.stderr)

    def test_email_tls_explicit_true_stays_on(self):
        for raw in ("True", "true", "1", "yes", "on"):
            with self.subTest(raw):
                values, result = self.email_tls(EMAIL_USE_TLS=raw)
                self.assertEqual(values, [True], result.stderr)

    def test_email_tls_can_be_turned_off_only_explicitly(self):
        for raw in ("False", "false", "0", "no", "off"):
            with self.subTest(raw):
                values, result = self.email_tls(EMAIL_USE_TLS=raw)
                self.assertEqual(values, [False], result.stderr)

    def test_email_tls_invalid_values_refuse_startup_without_echoing_them(self):
        for raw in ("flase", "disabled", "2"):
            with self.subTest(raw):
                values, result = self.email_tls(EMAIL_USE_TLS=raw)
                self.assertIsNone(values)
                self.assertIn("EMAIL_USE_TLS", result.stderr)
                self.assertNotIn(f"'{raw}'", result.stderr)

    def test_blank_flags_use_their_own_defaults(self):
        """Blank means unset: preload off, HTTPS on in production, plain HTTP in debug."""
        values, result = self.read_settings(
            ("SECURE_HSTS_PRELOAD", "HTTPS"), DJANGO_SECRET_KEY=STRONG_KEY,
            DJANGO_HSTS_PRELOAD="", DJANGO_HTTPS="",
        )
        self.assertEqual(values, [False, True], result.stderr)
        values, result = self.read_settings(("HTTPS",), DJANGO_DEBUG="True", DJANGO_HTTPS="")
        self.assertEqual(values, [False], result.stderr)

    # --- database timeouts ---

    def db_options(self, **env):
        """The default database's OPTIONS (None if absent), or None plus the failed result."""
        code = (
            "import sys, json; sys.argv = ['manage.py', 'runserver']; import config.settings as s; "
            "print(json.dumps(s.DATABASES['default'].get('OPTIONS', 'absent')))"
        )
        result = self.run_python(code, DJANGO_DEBUG="True", **env)
        if result.returncode != 0:
            return None, result
        return json.loads(result.stdout.strip().splitlines()[-1]), result

    def test_postgres_gets_default_connect_and_statement_timeouts(self):
        db, result = self.db_options(DB_NAME="x")
        self.assertEqual(
            db,
            {"connect_timeout": 5, "options": "-c statement_timeout=20000"},
            result.stderr,
        )

    def test_zero_turns_both_timeouts_off(self):
        db, result = self.db_options(DB_NAME="x", DB_CONNECT_TIMEOUT="0", DB_STATEMENT_TIMEOUT="0")
        self.assertEqual(
            db,
            {"connect_timeout": 0, "options": "-c statement_timeout=0"},
            result.stderr,
        )

    def test_a_bad_timeout_value_does_not_start(self):
        db, result = self.db_options(DB_NAME="x", DB_STATEMENT_TIMEOUT="abc")
        self.assertIsNone(db)
        self.assertIn("DB_STATEMENT_TIMEOUT", result.stderr)
        db, result = self.db_options(DB_NAME="x", DB_CONNECT_TIMEOUT="-1")
        self.assertIsNone(db)
        self.assertIn("DB_CONNECT_TIMEOUT", result.stderr)

    def test_sqlite_fallback_has_no_options(self):
        db, result = self.db_options()
        self.assertEqual(db, "absent", result.stderr)


class LiveStatementTimeoutTests(SimpleTestCase):
    databases = {"default"}

    def test_the_connection_carries_the_statement_timeout(self):
        seconds = getattr(settings, "DB_STATEMENT_TIMEOUT", None)
        if connection.vendor != "postgresql" or seconds is None:
            self.skipTest("needs PostgreSQL configured with DB_NAME")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT setting::int FROM pg_settings WHERE name = 'statement_timeout'"
            )
            self.assertEqual(cursor.fetchone()[0], seconds * 1000)
