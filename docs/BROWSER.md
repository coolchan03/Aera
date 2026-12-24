# Browser edition (GitHub Pages)

The web app with its Python running inside the page (Pyodide, loaded from jsDelivr). Start a company, open the
example, or open a `.aera` file; download it when done. The file is never uploaded, and it is lost if the page
closes before it is downloaded.

- Books are written by `aera.xml_engine`, not by GnuCash. Tests compare it with the real engine after each kind
  of change (`tests/test_xml_engine.py`, with `AERA_RUN_NATIVE=1`).
- Build: `python scripts/build_pages.py site`. Publish: the `pages` workflow, after Settings > Pages > Source is
  set to "GitHub Actions".
- Not checked: company files with a password or users, large files, phones other than a Chromium-sized window,
  live bank feeds and AI (both need the desktop or server).
