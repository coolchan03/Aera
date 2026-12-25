"""The web page follows design-system/aera: same tokens, one grouped navigation, no raw JSON or browser prompts."""
import json
import pathlib
import re
import unittest

from aera.web import INDEX_HTML
from aera.web_screens import SCREENS

TOKENS = json.loads((pathlib.Path(__file__).parents[1] / "design-system/aera/aera-tokens.json").read_text())


class WebDesignTests(unittest.TestCase):
    def test_colours_are_the_design_tokens(self):
        blocks = re.findall(r"\{color-scheme:(light|dark);([^}]*)\}", INDEX_HTML)
        self.assertEqual([name for name, _ in blocks], ["light", "dark", "dark"])
        for name, body in blocks:
            found = dict(part.split(":") for part in body.replace("--", "").strip(";").split(";"))
            self.assertEqual({k.replace("-", "_"): v for k, v in found.items()}, TOKENS["themes"][name])

    def test_every_colour_variable_used_is_defined(self):
        used = set(re.findall(r"var\(--([a-z-]+)\)", INDEX_HTML))
        self.assertLessEqual(used, {k.replace("_", "-") for k in TOKENS["themes"]["light"]})

    def test_every_screen_has_a_place_in_the_navigation(self):
        groups = next(line for line in INDEX_HTML.splitlines() if line.startswith("const NAV_GROUPS="))
        panels = next(line for line in INDEX_HTML.splitlines() if line.startswith("const PANELS="))
        for key in re.findall(r"\['([a-z]+)','", panels):
            self.assertIn(f"'{key}'", groups)
        for key in SCREENS:
            self.assertIn(f"'s:{key}'", groups)

    def test_people_never_see_raw_json_or_browser_prompts(self):
        self.assertNotRegex(INDEX_HTML, r"JSON\.stringify\([^)]*null,2")
        self.assertNotRegex(INDEX_HTML, r"(?<![A-Za-z.])(alert|prompt|confirm)\(")

    def test_the_header_and_company_page_show_the_file_security_state(self):
        self.assertIn("Encrypted file", INDEX_HTML)
        self.assertIn("Plaintext file", INDEX_HTML)
        self.assertIn("File encryption", INDEX_HTML)
        self.assertIn("Off: plaintext on disk", INDEX_HTML)


if __name__ == "__main__":
    unittest.main()
