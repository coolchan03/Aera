# Aera design system

The UI UX Pro Max generator was run from project-local, pinned source assets. The upstream revision and all copied-file hashes are recorded in ../../evidence/upstream/ui-skill-files.json.

1. MASTER.md is the unmodified generated design seed.
2. pages/desktop-workspace.md contains the reviewed Aera-wide application overrides.
3. aera-tokens.json is the explicit light/dark token contract.
4. ../../evidence/upstream/design-token-contrast.json records computed palette checks.

The tokens are applied to the desktop app by `src/aera/ui/theme.py` (Qt style sheet, palette, font). `tests/test_ui_theme.py` checks that the copy in that module still equals aera-tokens.json and that the contrast pairs hold. Rendered offscreen checks are in `evidence/ui-theme/`. This is a theme pass only; the M05 UI review and its fixes remain open in `docs/ROADMAP.md`.

The generator returned a valid Financial Dashboard style match but a marketing landing-page pattern. The application navigation and financial interaction rules are explicit Aera requirements. The generator's dark palette/light-mode label and light-default restriction were reviewed and overridden. These are design artifacts; they do not claim an implemented or tested application interface.

Reproduce the seed from the project root with Python (bytecode disabled and TEMP/TMP directed to P:):

    python .agents/skills/ui-ux-pro-max/scripts/search.py "accounting dashboard" --design-system --density 8 --variance 2 -p Aera --persist -f markdown --output-dir "<absolute P: project root>"

Existing generated files are retained by default; do not use --force to overwrite later design decisions. Run scripts/check_design_tokens.py to recalculate the token checks. A selected UI framework should use a separate stack-specific skill query when implementation begins.

## Persistence on this P: volume

The first attempt to persist the generated master failed with WinError 1 because the upstream create-if-absent path used a hard link unsupported by this filesystem. The current session explicitly authorized a --force retry for the missing, owned MASTER.md target. That retry created the master without changing the installed skill files. The original failure and successful retry are retained in ../../evidence/upstream/design-system-generation.log and ../../evidence/upstream/design-system-generation-retry.log; completion-result.json records the final result.

Keep existing design decisions by default. Use --force only for an intentional replacement under explicit authorization, after reading the existing master. The original generated master is a seed; the reviewed desktop-workspace override and Aera tokens remain the application contract.
