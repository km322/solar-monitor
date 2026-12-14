"""Dashboard sign-in: credentials, session cookies, the signing key and the brake on guessing."""

import stat
import tempfile
import unittest
from pathlib import Path

from solar_monitor import auth
from tests.helpers import Clock

LOGIN = ("family", "sun shine 42")
SECRET = b"k" * 32
WEEK = 7 * 86400
HALF_DAY = 12 * 3600


def cookie_header(set_cookie: str) -> str:
    """The ``Cookie`` header a browser sends back for a ``Set-Cookie`` value."""
    return set_cookie.split(";", 1)[0]


def attributes(set_cookie: str) -> dict[str, str]:
    parts = [part.strip() for part in set_cookie.split(";")[1:]]
    return {key.lower(): value for key, _, value in (part.partition("=") for part in parts)}


class SecretTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "data" / auth.SECRET_FILE

    def test_made_once_readable_only_by_this_user_and_then_reused(self):
        first = auth.load_secret(self.path)
        self.assertEqual(len(first), auth.SECRET_BYTES)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(auth.load_secret(self.path), first)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], [auth.SECRET_FILE])

    def test_an_unusable_key_file_is_replaced(self):
        self.path.parent.mkdir()
        self.path.write_bytes(b"short")
        secret = auth.load_secret(self.path)
        self.assertEqual(len(secret), auth.SECRET_BYTES)
        self.assertEqual(self.path.read_bytes(), secret)

    def test_a_key_that_cannot_be_read_names_the_file(self):
        self.path.mkdir(parents=True)
        with self.assertRaises(auth.SecretError) as caught:
            auth.load_secret(self.path)
        self.assertIn(str(self.path), str(caught.exception))
        self.assertIn("fix its permissions or delete it", str(caught.exception))

    def test_each_install_gets_its_own_key(self):
        other = self.path.with_name("other.key")
        self.assertNotEqual(auth.load_secret(self.path), auth.load_secret(other))


class CredentialTests(unittest.TestCase):
    def setUp(self):
        self.sessions = auth.Sessions(LOGIN, SECRET)

    def test_the_configured_username_and_password_match(self):
        self.assertTrue(self.sessions.credentials_match("family", "sun shine 42"))

    def test_the_username_ignores_case_and_surrounding_spaces(self):
        self.assertTrue(self.sessions.credentials_match(" Family ", "sun shine 42"))

    def test_the_password_must_match_exactly(self):
        for password in ("Sun shine 42", "sun shine 42 ", "sun shine", "", "sun shine 42x"):
            with self.subTest(password=password):
                self.assertFalse(self.sessions.credentials_match("family", password))

    def test_a_wrong_or_empty_username_does_not_match(self):
        for username in ("famliy", "", "family2"):
            with self.subTest(username=username):
                self.assertFalse(self.sessions.credentials_match(username, "sun shine 42"))


class CookieTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(1_800_000_000)
        self.sessions = auth.Sessions(LOGIN, SECRET, self.clock)

    def test_cookie_scripts_cannot_read_and_other_sites_do_not_send(self):
        for remember in (False, True):
            cookie = self.sessions.cookie(remember)
            self.assertTrue(cookie.startswith(f"{auth.COOKIE_NAME}="), cookie)
            attrs = attributes(cookie)
            self.assertIn("httponly", attrs)
            self.assertEqual(attrs["samesite"], "Lax")
            self.assertEqual(attrs["path"], "/")

    def test_without_stay_signed_in_the_browser_drops_it_and_it_ends_after_12_hours(self):
        cookie = self.sessions.cookie(remember=False)
        self.assertNotIn("max-age", attributes(cookie))
        self.assertNotIn("expires", attributes(cookie))
        self.clock.now += HALF_DAY - 1
        self.assertTrue(self.sessions.signed_in(cookie_header(cookie)))
        self.clock.now += 1
        self.assertFalse(self.sessions.signed_in(cookie_header(cookie)))

    def test_stay_signed_in_lasts_exactly_one_week_however_often_it_is_used(self):
        cookie = self.sessions.cookie(remember=True)
        self.assertEqual(attributes(cookie)["max-age"], str(WEEK))
        for _ in range(6):
            self.clock.now += 86400
            self.assertTrue(self.sessions.signed_in(cookie_header(cookie)))
        self.clock.now += 86400 - 1
        self.assertTrue(self.sessions.signed_in(cookie_header(cookie)))
        self.clock.now += 1
        self.assertFalse(self.sessions.signed_in(cookie_header(cookie)))

    def test_no_cookie_or_an_empty_one_is_signed_out(self):
        for header in (None, "", f"{auth.COOKIE_NAME}=", "other=1"):
            with self.subTest(header=header):
                self.assertFalse(self.sessions.signed_in(header))

    def test_a_changed_or_forged_cookie_is_refused(self):
        value = cookie_header(self.sessions.cookie(remember=True)).split("=", 1)[1]
        expires, signature = value.split(".")
        later = str(int(expires) + WEEK)
        for forged in (
            f"{later}.{signature}",
            f"{expires}.{signature[:-1]}{'A' if signature[-1] != 'A' else 'B'}",
            f"{expires}.",
            f"{expires}",
            f".{signature}",
            f"{'٣' * len(expires)}.{signature}",
            f"-{expires}.{signature}",
            f"{expires}.{signature}.extra",
            "garbage",
        ):
            with self.subTest(forged=forged):
                self.assertFalse(self.sessions.signed_in(f"{auth.COOKIE_NAME}={forged}"))

    def test_a_cookie_signed_with_another_key_is_refused(self):
        other = auth.Sessions(LOGIN, b"o" * 32, self.clock)
        self.assertFalse(self.sessions.signed_in(cookie_header(other.cookie(remember=True))))

    def test_changing_the_password_or_username_signs_everyone_out(self):
        cookie = cookie_header(self.sessions.cookie(remember=True))
        for login in (("family", "new password"), ("parents", "sun shine 42")):
            with self.subTest(login=login):
                self.assertFalse(auth.Sessions(login, SECRET, self.clock).signed_in(cookie))
        self.assertTrue(auth.Sessions(LOGIN, SECRET, self.clock).signed_in(cookie))

    def test_other_cookies_from_this_computer_do_not_get_in_the_way(self):
        session = cookie_header(self.sessions.cookie(remember=True))
        header = f'theme="dark; broken; =nameless; {session}; other_solar_session=1'
        self.assertTrue(self.sessions.signed_in(header))

    def test_any_valid_copy_of_the_cookie_is_enough(self):
        good = cookie_header(self.sessions.cookie(remember=True))
        self.assertTrue(self.sessions.signed_in(f"{auth.COOKIE_NAME}=stale.value; {good}"))

    def test_signing_out_clears_the_cookie_with_the_same_name_and_path(self):
        attrs = attributes(auth.CLEAR_COOKIE)
        self.assertTrue(auth.CLEAR_COOKIE.startswith(f"{auth.COOKIE_NAME}=;"))
        self.assertEqual(attrs["max-age"], "0")
        self.assertEqual(attrs["path"], "/")


class ThrottleTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(1_800_000_000)
        self.throttle = auth.Throttle(self.clock)

    def fail(self, times, address="192.168.1.20"):
        for _ in range(times):
            self.throttle.failed(address)

    def test_four_wrong_tries_still_allow_another(self):
        self.fail(4)
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 0)

    def test_five_wrong_tries_in_a_row_lock_that_address_for_15_minutes(self):
        self.fail(5)
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 15 * 60)
        self.assertEqual(self.throttle.wait_seconds("192.168.1.21"), 0)
        self.clock.now += 15 * 60 - 1
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 1)
        self.clock.now += 1
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 0)

    def test_after_a_lockout_the_count_starts_again(self):
        self.fail(5)
        self.clock.now += 15 * 60 + 1
        self.fail(1)
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 0)

    def test_a_right_password_forgets_earlier_wrong_tries(self):
        self.fail(4)
        self.throttle.succeeded("192.168.1.20")
        self.fail(4)
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 0)

    def test_wrong_tries_far_apart_do_not_add_up(self):
        for _ in range(10):
            self.fail(1)
            self.clock.now += 15 * 60 + 1
        self.assertEqual(self.throttle.wait_seconds("192.168.1.20"), 0)

    def test_many_addresses_do_not_grow_memory_without_bound(self):
        for n in range(auth.MAX_TRACKED_ADDRESSES + 1):
            self.throttle.failed(f"10.0.{n // 256}.{n % 256}")
        self.clock.now += 15 * 60 + 1
        self.throttle.failed("192.168.1.20")
        self.assertEqual(len(self.throttle._failures), 1)

    def test_the_wait_is_said_in_whole_minutes(self):
        self.assertEqual(auth.wait_message(900), "Too many wrong tries. Try again in 15 minutes.")
        self.assertEqual(auth.wait_message(61), "Too many wrong tries. Try again in 2 minutes.")
        self.assertEqual(auth.wait_message(1), "Too many wrong tries. Try again in 1 minute.")


class SigninPageTests(unittest.TestCase):
    def test_a_plain_form_that_posts_to_login(self):
        page = auth.signin_page().decode()
        self.assertIn('<form class="card signin-card" method="post" action="/login">', page)
        self.assertIn('name="username"', page)
        self.assertIn('name="password" type="password"', page)
        self.assertIn('name="remember" value="1"', page)
        self.assertNotIn("<script", page)
        self.assertNotIn("signin-error", page)

    def test_what_was_typed_is_kept_escaped_and_the_error_is_shown(self):
        page = auth.signin_page("Wrong username or password.", '"><script>x</script>', remember=True).decode()
        self.assertIn('role="alert">Wrong username or password.</p>', page)
        self.assertIn('value="&quot;&gt;&lt;script&gt;x&lt;/script&gt;"', page)
        self.assertNotIn("<script>", page)
        self.assertIn('value="1" checked', page)
