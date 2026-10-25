"""Rendered theme integration; Django's test runner supplies an isolated test DB.

Run with: python manage.py test applications.test_theme
No uploaded files or collected-static manifest are required.
"""

from html.parser import HTMLParser
from pathlib import Path
import re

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

        notification_scripts = [
            element for element in page.elements
            if element["tag"] == "script"
            and element["attrs"].get("src") == static("js/notifications.js")
        ]
        self.assertEqual(
            len(notification_scripts),
            1,
            "Load the centralized notification behavior exactly once",
        )

    def test_public_landing_has_theme_switch_and_early_assets(self):
        self.assert_theme_page("landing")

    def test_nexaris_homepage_branding_logo_copy_and_routes(self):
        response = self.client.get(reverse("landing"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode(response.charset)
        page = ThemePageParser(body)
        logos = [
            element for element in page.elements
            if element["tag"] == "img"
            and element["attrs"].get("src") == static("nav.png")
        ]

        self.assertEqual(len(logos), 1)
        logo = logos[0]["attrs"]
        self.assertEqual(logo.get("alt"), "Nexaris — Your Career. One Smart Journey.")
        self.assertIn("object-contain", logo.get("class", ""))
        self.assertIn("w-28", logo.get("class", ""))
        self.assertIn("sm:w-36", logo.get("class", ""))
        self.assertIsNotNone(finders.find("nav.png"))
        self.assertContains(response, "<title>Nexaris | Your Career. One Smart Journey.</title>", html=True)
        self.assertContains(response, "Your Career.")
        self.assertContains(response, "One Smart Journey.")
        self.assertContains(response, "Discover opportunities. Manage applications.")
        self.assertContains(response, "Your Next Opportunity Starts Here")
        self.assertContains(response, "Smart Job Discovery")
        self.assertContains(response, "Application Tracking")
        self.assertContains(response, "AI Resume Analysis")
        self.assertContains(response, "Personalized Job Suggestions")
        self.assertContains(response, f'href="{reverse("register")}"')
        self.assertContains(response, 'href="#features"')
        self.assertContains(response, f'href="{static("favicon.ico")}"')
        self.assertNotIn("JobTracker", body)
        self.assertNotIn("Job Tracker", body)
        self.assertNotIn("Alex Rivera", body)
        self.assertNotIn("+38% vs last month", body)

    def test_shared_navbar_brand_is_nexaris_on_authenticated_and_account_pages(self):
        self.client.force_login(self.user)
        dashboard = self.client.get(reverse("dashboard"))
        self.assertEqual(dashboard.status_code, 200)
        dashboard_body = dashboard.content.decode(dashboard.charset)
        self.assertContains(dashboard, f'src="{static("nav.png")}"')
        self.assertContains(dashboard, 'alt="Nexaris — Your Career. One Smart Journey."')
        self.assertNotIn("JobTracker", dashboard_body)
        self.assertNotIn("Job Tracker", dashboard_body)

        self.client.logout()
        for page_name in ("login", "register"):
            with self.subTest(page=page_name):
                response = self.client.get(reverse(page_name))
                self.assertEqual(response.status_code, 200)
                body = response.content.decode(response.charset)
                self.assertContains(response, f'src="{static("nav.png")}"')
                self.assertContains(response, "Nexaris")
                self.assertNotIn("JobTracker", body)
                self.assertNotIn("Job Tracker", body)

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
        for asset in ("js/theme.js", "js/notifications.js", "css/theme.css"):
            with self.subTest(asset=asset):
                asset_path = finders.find(asset)
                self.assertIsNotNone(asset_path, "The referenced theme asset must be collectable")
                self.assertTrue(Path(asset_path).is_file())
                self.assertTrue(Path(asset_path).read_text(encoding="utf-8").strip())

    def test_notification_behavior_uses_independent_three_second_timers(self):
        script = Path(settings.BASE_DIR, "static", "js", "notifications.js").read_text(
            encoding="utf-8"
        )
        self.assertIn("const AUTO_DISMISS_MS = 3000", script)
        self.assertIn("const timers = new WeakMap()", script)
        self.assertIn("new MutationObserver", script)
        self.assertIn("data-notification-dismiss", script)
        self.assertIn("notificationPersistent", script)

    def test_success_messages_render_as_auto_dismiss_notifications(self):
        user = get_user_model().objects.create_user(
            username="notification-login-user",
            password="NotificationPass123!",
        )
        response = self.client.post(
            reverse("login"),
            {"username": user.username, "password": "NotificationPass123!"},
            follow=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"Welcome back, {user.username}!")
        self.assertContains(response, 'data-notification-persistent="false"')
        self.assertContains(response, "data-auto-dismiss-notification")
        self.assertContains(response, "data-notification-dismiss")

    def test_dark_palette_is_complete_and_theme_styles_do_not_add_gradients(self):
        stylesheet = Path(settings.BASE_DIR, "static", "css", "theme.css").read_text(encoding="utf-8")
        expected_palette = {
            "#171717",
            "#242424",
            "#2B2B2B",
            "#333333",
            "#3A3A3A",
            "#F5F5F5",
            "#B8B8B8",
            "#929292",
            "#FF8A00",
            "#FFC928",
            "#22C7A8",
            "#FFB547",
            "#FF536B",
        }
        self.assertTrue(expected_palette.issubset(set(re.findall(r"#[0-9A-Fa-f]{6}", stylesheet))))
        self.assertNotIn("linear-gradient", stylesheet)
        self.assertNotIn("radial-gradient", stylesheet)

    def test_theme_has_distinct_light_tokens_and_responsive_safety_rules(self):
        stylesheet = Path(settings.BASE_DIR, "static", "css", "theme.css").read_text(encoding="utf-8")
        self.assertIn(":root {", stylesheet)
        self.assertIn("html.dark {", stylesheet)
        self.assertIn("--theme-background: #f7f7f8", stylesheet)
        self.assertIn("--theme-accent: #A94700", stylesheet)
        self.assertIn("--theme-accent-strong: #FF8A00", stylesheet)
        self.assertIn("--theme-accent-soft: #FFF4E5", stylesheet)
        self.assertIn("--theme-background: #171717", stylesheet)
        self.assertIn("--theme-panel: #242424", stylesheet)
        self.assertIn("--theme-elevated: #2B2B2B", stylesheet)
        self.assertIn("overflow-x: hidden", stylesheet)
        self.assertIn(".dashboard-chart-slot", stylesheet)

    def test_sidebar_active_and_quick_add_have_explicit_contrast_rules(self):
        stylesheet = Path(settings.BASE_DIR, "static", "css", "theme.css").read_text(encoding="utf-8")
        self.assertIn(".sidebar-nav-item.bg-gradient-to-r", stylesheet)
        self.assertIn(".sidebar-quick-add", stylesheet)
        self.assertIn("--sidebar-background: #FFFFFF", stylesheet)
        self.assertIn("--sidebar-panel: #F7F7F8", stylesheet)
        self.assertIn("--sidebar-hover: #F1F2F3", stylesheet)
        self.assertIn("--sidebar-accent: #A94700", stylesheet)
        self.assertIn("--sidebar-active-background: #FFF4E5", stylesheet)
        self.assertIn("--sidebar-active-text: #8F3900", stylesheet)
        self.assertIn("--sidebar-background: #1B1B1B", stylesheet)
        self.assertIn("--sidebar-text: #F5F5F5", stylesheet)
        self.assertIn("--sidebar-border: #3A3A3A", stylesheet)
        self.assertIn("background-color: var(--sidebar-background)", stylesheet)
        self.assertIn("html #app-sidebar .sidebar-nav-item:not(.bg-gradient-to-r)", stylesheet)
        self.assertIn("html .header-brand-icon", stylesheet)
        self.assertIn("Site-wide LeetCode-style orange theme bridge", stylesheet)
        self.assertIn("html.dark #app-sidebar .sidebar-nav-item:not(.bg-gradient-to-r)", stylesheet)
        self.assertIn("html.dark #home h1 span.bg-clip-text", stylesheet)
        self.assertNotIn("#2563eb", stylesheet.lower())

    def test_authenticated_sidebar_labels_and_navbar_brand_are_present(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode(response.charset)

        for label in (
            "Dashboard",
            "Applications",
            "Resume Analysis",
            "Job Matches",
            "Add Job",
            "My Profile",
            "Quick Add",
        ):
            with self.subTest(label=label):
                self.assertIn(label, body)

        self.assertIn('id="app-sidebar"', body)
        self.assertIn("sidebar-quick-add", body)
        self.assertIn("html .header-brand-icon", Path(
            settings.BASE_DIR, "static", "css", "theme.css"
        ).read_text(encoding="utf-8"))

    def test_authenticated_shell_allows_page_scroll_without_horizontal_overflow(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        body = response.content.decode(response.charset)
        self.assertIn("min-h-screen", body)
        self.assertIn("overflow-x-hidden", body)
        self.assertIn("min-w-0", body)
