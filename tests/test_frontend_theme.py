import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

TEMPLATES_DIR = Path(settings.BASE_DIR) / "templates"


def _luminance(color):
    channels = [channel / 255 for channel in color]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(foreground, background):
    first, second = _luminance(foreground), _luminance(background)
    return (max(first, second) + 0.05) / (min(first, second) + 0.05)


def _composite(foreground, background, opacity):
    return tuple(
        foreground_channel * opacity + background_channel * (1 - opacity)
        for foreground_channel, background_channel in zip(foreground, background)
    )


class FrontendThemeTemplateTests(SimpleTestCase):
    def test_theme_is_initialized_before_styles_and_exposes_a_shared_toggle(self):
        base_template = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
        boot_script = base_template.index("localStorage.getItem('dripay-theme')")
        stylesheet = base_template.index("<style>")
        self.assertLess(boot_script, stylesheet)
        self.assertIn("document.documentElement.dataset.theme = theme", base_template)
        self.assertIn("(prefers-color-scheme: light)", base_template)
        self.assertIn("window.setDripayTheme", base_template)
        self.assertIn("color-scheme: dark", base_template)
        self.assertIn("color-scheme: light", base_template)

        toggle = (TEMPLATES_DIR / "components" / "_theme_toggle.html").read_text(encoding="utf-8")
        self.assertIn('data-lucide="sun"', toggle)
        self.assertIn('data-lucide="moon"', toggle)
        self.assertIn("Switch to light mode", toggle)
        self.assertIn("Switch to dark mode", toggle)
        for template in ("base_app.html", "base_auth.html", "public/landing.html"):
            self.assertIn(
                '{% include "components/_theme_toggle.html" %}',
                (TEMPLATES_DIR / template).read_text(encoding="utf-8"),
            )

    def test_templates_have_no_hard_coded_white_or_black_text_utilities(self):
        utility_pattern = re.compile(r"\b(?:text-white|bg-black)(?:/\d+)?\b")
        offenders = [
            f"{path.relative_to(TEMPLATES_DIR)}: {match.group(0)}"
            for path in TEMPLATES_DIR.rglob("*.html")
            for match in utility_pattern.finditer(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [])

    def test_theme_text_pills_and_buttons_meet_wcag_aa_contrast(self):
        base_template = (TEMPLATES_DIR / "base.html").read_text(encoding="utf-8")
        theme_blocks = {
            "dark": re.search(r":root\s*\{([^}]*)\}", base_template).group(1),
            "light": re.search(
                r':root\[data-theme="light"\]\s*\{([^}]*)\}', base_template
            ).group(1),
        }
        status_colors = ("muted", "accent", "success", "locked", "converting", "paid", "danger")
        button_pairs = (
            ("accent-ink", "accent-strong"),
            ("accent-ink", "accent-hover-strong"),
            ("success-ink", "success-strong"),
            ("success-ink", "success-hover"),
            ("danger-ink", "danger-strong"),
            ("danger-ink", "danger-hover"),
        )

        for theme, block in theme_blocks.items():
            variables = {
                name: tuple(map(int, channels.split()))
                for name, channels in re.findall(
                    r"--c-([\w-]+):\s*(\d+\s+\d+\s+\d+)", block
                )
            }
            checks = [
                ("body", variables["ink"], variables["bg"]),
                ("muted on card", variables["muted-text"], variables["card"]),
                ("muted on raised", variables["muted-text"], variables["raised"]),
            ]
            for name in status_colors:
                checks.append(
                    (
                        f"{name} status pill",
                        variables[f"{name}-text"],
                        _composite(variables[name], variables["card"], 0.08),
                    )
                )
            checks.extend(
                (f"{foreground} on {background}", variables[foreground], variables[background])
                for foreground, background in button_pairs
            )

            for name, foreground, background in checks:
                self.assertGreaterEqual(
                    _contrast_ratio(foreground, background),
                    4.5,
                    f"{theme} {name} contrast is below 4.5:1",
                )
