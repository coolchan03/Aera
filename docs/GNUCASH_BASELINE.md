# GnuCash native baseline

## Current gate

The selected baseline is the unchanged GnuCash 5.17 engine with SQL and native Python bindings. A completed build/test gate requires the evidence below; source acquisition or Python script syntax checks alone do not pass it.

At this preparation checkpoint, the GnuCash 5.17 engine and Windows master source archives have been downloaded and verified. The documentation archive retry uses the corrected official release URL; its completion must be checked in the archive receipt. The dated MSYS2 base archive has been SHA256-verified, but extraction has not completed in the latest observed process output. Four synthetic child-environment checks pass. Native configuration, compilation, upstream tests, installation, and Python runtime import have not run. Consult evidence/gnucash/baseline-preparation.json, archive-prefetch.json, build-stages.json, and stage logs for the latest observed evidence. Aera must fail closed while the native runtime is unavailable.

This is a library-only baseline. The Windows GUI, documentation outputs, online banking, and OFX integration are outside this first build configuration.

## Pinned upstream inputs

| Input | Ref | Commit |
|---|---|---|
| Gnucash/gnucash | 5.17 | 0e302675fff4bf6dccf62ba876c7d306b7152d0e |
| Gnucash/gnucash-on-windows | master | 9e7588894098355f432eac05e3aa8ea13df4d467 |
| Gnucash/gnucash-docs | 5.17 | 6627658b6b47bef1e4e89afe2e2cb3af9db938cd |
| Gnucash/gnucash-on-windows | future support | 45354b1233ee11847d3ddc1264bc05eebea324f8 |

The fallback development engine candidate is 515c96a83dc154710b5842775676b3c88d01b3a7 on GnuCash's future branch. It is not the selected stable baseline and is not claimed built.

The GnuCash release archive is used for the stable build so that upstream-generated release files are preserved. Its published SHA256 is bb5a2196a6ac3a3947ad2213d3e60678a8823dd93acb9ca96b41e20168c56052. The documentation release archive's published SHA256 is b02c3abb7e24379ad414c43257f45e7f54b527a3862ff896d03ee1ce02633699.

The downloaded Windows future support ZIP was observed at SHA256 0812f860ca29d405a092d96f34cc95e52ef60ff38a08af1217ffae01c5e40645. That archive contains 100 entries and 461,890 uncompressed bytes.

The acquisition script fully extracts the core GnuCash source. It retains complete Windows support and documentation archives inside their canonical upstream directories, recording extraction: archive_only. Their full source and license bytes remain available without creating thousands of irrelevant documentation files during the engine build. Archive-only acquisition is not a documentation build or a checked-out repository.

## Independent archive prefetch

scripts/gnucash-prefetch-archives.py can retain the three selected source archives independently while portable-toolchain extraction is still running. It uses the separate D:\AI Projects\Aera\build\archive-prefetch-gnucash namespace and records evidence/gnucash/archive-prefetch.json. Each record includes the exact selected repository/ref/commit, archive URL, observed byte count and SHA256, a distinct published release hash where available, and an inventory of license/copyright/notice files inside the complete archive. It does not extract source files, execute upstream content, modify the acquisition runner, or mark a native build/test gate passed.

The prefetch is a separate cache, not a readiness marker for a build. Its observed download evidence can update the upstream manifest; the main acquisition workflow must still verify bytes and complete its own source staging.

## Toolchain and storage

All source, downloaded archives, toolchains, package caches, staging, build products, runtime profiles, logs, and synthetic test files remain on D:. The new toolchain lives at D:\AeraToolchains\msys64 and the engine install prefix is D:\AeraToolchains\gnucash-5.17. Sources, downloads, staging, build outputs, runtime profiles, and evidence remain in the assigned project/worktree. No existing directory is relocated. Existing Windows Python, Git, and tar executables on C: may be invoked; no installer or global configuration change is part of this workflow.

The portable base is the dated MSYS2 2026-11-20 archive. Its fixed SHA256, verified from official GitHub release asset metadata, is bd267f65e3656706d5e3b27d4f7d6c498e8ee3a54fcc3be200b7079bfc01f74a (42,463,788 bytes). Acquisition enforces that digest before extraction and records it in toolchain-bootstrap.json. The earlier exploratory moving nightly URL is not used by the production acquisition script.

Windows tar/libarchive performs extraction into a D: staging directory before the complete root is renamed into place. Archive headers are inspected first; hardlink entries are materialized as duplicate files with their exact archived content because exFAT does not support Windows hardlinks. No os.link call is used. A symlink-bearing archive fails with the exact entry rather than silently changing its semantics. Existing source directories are not silently overwritten. Incomplete exploratory clones/staging are preserved for inspection.

Local readiness markers live under the untracked build/acquisition-state directory. Tracked source and toolchain provenance files do not serve as proof that a fresh checkout has already extracted its dependencies.

The official Windows PowerShell setup script is not executed: it contains UserProfile Downloads and ProgramFiles installer destinations. Its future-branch dependency definitions inform the portable setup instead. The package scope is GCC, CMake, Ninja, pkgconf, Perl, Boost, gettext, GTest, XML/XSLT, GLib, Python, zlib, and the upstream GnuCash repository's Guile, libdbi drivers, and patched SWIG.

The first dependency provisioning uses the rolling MSYS2 and official GnuCash dependency repositories, then records the installed package versions and hashes of complete cached package archives. Later rebuilds do not upgrade packages: they compare the installed inventory and retained archive hashes against toolchain-lock.json. An altered inventory fails the rebuild. This describes a repeatable locked toolchain procedure, not a claim of bit-for-bit reproducible executable output.

## Filesystem and path qualification

The observed P: volume is the local EXTREME SSD, formatted exFAT. It had approximately 424 GB free when inspected. New-path operations were unusually slow during the initial session. A read-only System-log query found no matching storage warning/error events during its three-hour window; it did not establish a cause for the latency. No disk repair, remount, format change, or drive mapping was attempted. The project moved to the D: drive on 2026-12-14; paths in this document now point there.

MSYS2 recommends a short ASCII path on NTFS without spaces. The new toolchain and install prefix use short ASCII paths without spaces. The assigned source/build paths still contain spaces and the volume is exFAT, so compatibility must be demonstrated by actual initialization, configuration, compilation, and tests. Quoting is necessary but is not proof that every dependency supports this layout. The runner records the precise failed stage if an upstream tool rejects it.

Every Bash/CMake argument is quoted. GNC_SHELL and MINGW64 are explicit because GnuCash 5.17 otherwise uses a compiler-path heuristic containing the literal string msys2. CMake is given the portable UCRT64 Python executable and Python3_FIND_REGISTRY=NEVER, avoiding selection of the unrelated installed Windows CPython through the registry.

## Running the workflow

The committed acquisition entrypoint is scripts/gnucash-prepare.py. It includes the verified documentation asset URL under the Gnucash/gnucash release. An older in-flight gnucash-acquire.py job is left unchanged during extraction and is excluded from this preparation commit. Its known URL defect is recorded in evidence/gnucash/acquisition-url-correction.json; do not use that older working file for a future clean-cache run until it is corrected after the job ends.

Use the existing Python with -B so bytecode caches are not written to its installation.

    Set-Location -LiteralPath 'D:\AI Projects\Aera'
    $env:TEMP = 'D:\AI Projects\Aera\build\tmp'
    $env:TMP = $env:TEMP
    & 'C:\Users\Alex\AppData\Local\Programs\Python\Python313\python.exe' -B '.\scripts\gnucash-prepare.py'
    & 'C:\Users\Alex\AppData\Local\Programs\Python\Python313\python.exe' -B '.\scripts\gnucash-build-runner.py' --provision

The first build may use --wait while acquisition runs. For subsequent builds, omit --provision; the recorded toolchain is enforced.

The build configures WITH_GNUCASH=OFF, WITH_PYTHON=ON, WITH_SQL=ON, WITH_AQBANKING=OFF, and WITH_OFX=OFF. Upstream sources are not patched.

The runner initializes the extracted MSYS2 base once with an isolated portable profile. It constructs each child environment from an empty mapping, retaining only the Windows system-directory identity. PATH, COMSPEC, PATHEXT, the MSYS shell, and build settings are explicit. Host service credentials, arbitrary PATH entries, shell startup hooks, compiler overrides, Python/Guile module overrides, and GnuCash scrub/development flags are not inherited. Temporary, application-data, profile, Python, GnuCash, and XDG directories point to the confined D: runtime directory; HOME is not repurposed. Guile automatic compilation is disabled and GSettings uses memory.

The synthetic environment checks in scripts/gnucash-test-build-environment.py do not read or print host environment values, create files, or launch native tooling. Their inputs include fixed synthetic credential-shaped sentinels. These checks establish the process-environment boundary only; they do not establish GnuCash build or runtime compatibility.

## Required evidence

A valid baseline requires all of these gates:

1. Source and bootstrap archives match their locked SHA256 values.
2. The source file/link inventory and file bytes match the release archive before compilation.
3. CMake selects the intended portable compiler, shell, Python headers, and Python import library.
4. The regular build exits successfully.
5. Upstream's check target builds its additional test dependencies and exits successfully. LastTest.log and the test inventory are retained; skipped/disabled tests must be disclosed in the readout.
6. Installation succeeds.
7. The native Python interpreter imports both the expected gnucash package and its extension from the exact install directory selected for that Python ABI.
8. A final source verification runs after configure/build/check/install/import, including on failure. An integrity error is recorded without hiding the original build failure.

The success marker reports verified build/check/import execution. It does not establish GUI functionality, all accounting features, or Aera company posting behavior. Native save/reopen and accounting round trips remain explicit integration gates for Aera's isolated worker.

## Integration boundary

The installed UCRT64 Python must run the SWIG binding. Ordinary Windows CPython is not assumed ABI-compatible with that extension. The runner records the selected interpreter, prefix, and Python package directory. The import probe retains explicit os.add_dll_directory handles for the GnuCash and UCRT64 binary directories, matching MSYS2 Python's documented DLL-loading behavior.

Aera's adapter should execute native work in a dedicated process, use exact GncNumeric values, respect normal session locking, and preserve explicit errors. The source review found lifecycle and transaction-log details that make process isolation useful. The adapter must not implement an independent financial ledger while the native engine is unavailable.

## Primary references

- GnuCash release hashes: https://gnucash.org/news.phtml?lang=en_US
- GnuCash build options: https://wiki.gnucash.org/wiki/CMake
- GnuCash Windows build status: https://wiki.gnucash.org/wiki/Building_on_Windows
- GnuCash future Windows build support: https://github.com/Gnucash/gnucash-on-windows/tree/45354b1233ee11847d3ddc1264bc05eebea324f8
- Upstream test target behavior: https://wiki.gnucash.org/wiki/Testing
- MSYS2 archive initialization and path guidance: https://www.msys2.org/docs/installer/
- MSYS2 Python DLL loading: https://www.msys2.org/news/#2023-08-06-python-changed-behavior-when-loading-dll-dependencies-of-extension-modules
- Dated MSYS2 release: https://github.com/msys2/msys2-installer/releases/tag/2026-11-20
- Pinned native environment initialization: https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/core-utils/gnc-environment.c
- Pinned native prefix fallback: https://github.com/Gnucash/gnucash/blob/0e302675fff4bf6dccf62ba876c7d306b7152d0e/libgnucash/core-utils/binreloc.c
- Official SQLite Python example: https://wiki.gnucash.org/docs/STABLE/simple__sqlite__create_8py_source.html

License compatibility and reuse policy are tracked in the separate upstream audit. Source acquisition does not imply approval to copy every optional project's code into Aera.
