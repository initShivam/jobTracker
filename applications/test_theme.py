"""Rendered theme integration; Django's test runner supplies an isolated test DB.

Run with: python manage.py test applications.test_theme
No uploaded files or collected-static manifest are required.
"""

from html.parser import HTMLParser
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.test import Client, TestCase, override_settings
from django.urls import reverse


class ThemePageParser(HTMLParser):
    """Inspect rendered elements without depending on whitespace or attribute order."""

    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.in_head = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "head":
            self.in_head = True
        self.elements.append(
            {
                "tag": tag,
                "attrs": dict(attrs),
                "in_head": self.in_head,
                "position": len(self.elements),
            }
        )

    def handle_endtag(self, tag):
        if tag == "head":
            self.in_head = False

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


@override_settings(
    SECURE_SSL_REDIRECT=False,
    STORAGES={
        **settings.STORAGES,
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    },
)
class ThemePageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="theme-render-user")

    def setUp(self):
        self.client = Client()

    def assert_theme_page(self, url_name):
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        page = ThemePageParser(response.content.decode(response.charset))

        toggles = [
            element for element in page.elements
            if "data-theme-toggle" in element["attrs"]
        ]
        self.assertEqual(len(toggles), 1, "Each page should expose exactly one theme switch")
        toggle = toggles[0]
        self.assertEqual(toggle["tag"], "button", "Use a keyboard-operable native button")
        self.assertFalse(toggle["in_head"])
        attrs = toggle["attrs"]
        self.assertEqual(attrs.get("type"), "button", "Toggling must not submit a form")
        self.assertEqual(attrs.get("role"), "switch")
        self.assertEqual(attrs.get("aria-label"), "Dark mode")
        self.assertIn(attrs.get("aria-checked"), ("true", "false"))
        self.assertNotIn("disabled", attrs)
        self.assertNotIn("hidden", attrs)
        self.assertNotEqual(attrs.get("aria-hidden"), "true")

        theme_scripts = [
            element for element in page.elements
            if element["tag"] == "script"
            and element["attrs"].get("src") == static("js/theme.js")
        ]
        self.assertEqual(len(theme_scripts), 1, "Load the theme script exactly once")
        script = theme_scripts[0]
        self.assertTrue(script["in_head"], "Apply the initial theme in the document head")
        self.assertNotIn("async", script["attrs"])
        self.assertNotIn("defer", script["attrs"])
        self.assertIn(
            script["attrs"].get("type", "").lower(),
            ("", "text/javascript", "application/javascript"),
            "The initial theme needs a synchronous classic script",
        )

        tailwind_scripts = [
            element for element in page.elements
            if element["tag"] == "script"
            and "tailwind" in element["attrs"].get("src", "").lower()
        ]
        self.assertTrue(tailwind_scripts, "Expected the page's Tailwind asset")
        for tailwind in tailwind_scripts:
            self.assertLess(script["position"], tailwind["position"])

        styles = [
            element for element in page.elements
            if element["tag"] == "style"
            or (
                element["tag"] == "link"
                and "stylesheet" in (element["attrs"].get("rel") or "").lower().split()
            )
        ]
        for style in styles:
            self.assertLess(
                script["position"], style["position"],
                "Apply the theme before page styles to avoid a wrong-theme flash",
            )

        theme_styles = [
            element for element in styles
            if element["tag"] == "link"
            and element["attrs"].get("href") == static("css/theme.css")
        ]
        self.assertEqual(len(theme_styles), 1, "Load the shared theme stylesheet exactly once")
        stylesheet = theme_styles[0]
        self.assertTrue(stylesheet["in_head"])
        self.assertNotIn("disabled", stylesheet["attrs"])
        self.assertIn(stylesheet["attrs"].get("media", "").lower(), ("", "all", "screen"))

    def test_public_landing_has_theme_switch_and_early_assets(self):
        self.assert_theme_page("landing")

    def test_public_login_has_theme_switch_and_early_assets(self):
        self.assert_theme_page("login")

    def test_authenticated_dashboard_has_theme_switch_and_early_assets(self):
        self.client.force_login(self.user)
        self.assert_theme_page("dashboard")

    def test_authenticated_profile_has_theme_switch_and_early_assets(self):
        self.client.force_login(self.user)
        self.assert_theme_page("profile")

    def test_authenticated_analyzer_has_theme_switch_and_early_assets(self):
        self.client.force_login(self.user)
        self.assert_theme_page("resume_analysis")

    def test_theme_assets_are_discoverable_without_a_collected_manifest(self):
        for asset in ("js/theme.js", "css/theme.css"):
            with self.subTest(asset=asset):
                asset_path = finders.find(asset)
                self.assertIsNotNone(asset_path, "The referenced theme asset must be collectable")
                self.assertTrue(Path(asset_path).is_file())
                self.assertTrue(Path(asset_path).read_text(encoding="utf-8").strip())
