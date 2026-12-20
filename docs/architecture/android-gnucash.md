# GnuCash on Android (companion bundle)

Status: on 2026-12-20 the `android-build` workflow gained a `gnucash-pocket` job that builds the
pinned GnuCash Pocket development debug APK on GitHub Actions and uploads a downloadable bundle as
artifact `gnucash-pocket-android` (kept 90 days). GitHub Actions run 50655019892 passed both jobs
(`build` for Aera Mobile and `gnucash-pocket`). The artifact zip is 38,224,566 bytes and contains a
41,144,161-byte APK, `LICENSE`, `README.txt` and `SHA256SUMS`; the three checksums matched when the
artifact was downloaded on 2026-12-20. The APK is built from upstream source only; no upstream code
is copied into this repository. The artifact has not been installed or opened on a phone or
emulator.

## GnuCash has no Android ledger engine

The GnuCash project says that GnuCash itself is not available on mobile platforms. The apps on
Google Play and GitHub that use the GnuCash name are separate companion projects. They keep their
own records on the phone and export CSV, QIF, OFX or XML files for desktop GnuCash, or write the
SQLite database directly without the GnuCash engine. Aera keeps its rule: GnuCash is the only
ledger engine. Aera therefore does not ship a fake Android GnuCash engine and does not read or
write a GnuCash company file on the phone.

Aera Mobile (the `aera-android` artifact) is a different app. It opens an Aera sync file, shows
read-only Aera data, edits transactions offline, and sends the file back to desktop Aera for the
three-way merge. GnuCash Pocket is not part of Aera Mobile and does not use the Aera sync format.

## What the bundle contains

Artifact `gnucash-pocket-android` (a zip made by GitHub Actions) contains a folder
`gnucash-pocket-android`:

- `gnucash-pocket-3.3.1-development-debug.apk`: the development debug build.
- `LICENSE`: the upstream Apache License 2.0.
- `README.txt`: source, pinned commit, build command, permissions and install steps.
- `SHA256SUMS`: SHA-256 hashes of the other files.

## Source pin and build

| Item | Value |
| --- | --- |
| Upstream repository | https://github.com/GnuCash-Pocket/gnucash-android |
| License | Apache License 2.0 |
| Pinned commit | `3e8a9a976a0aa8d20c8d0edb1fe7c0dbaf950501` |
| Version | 3.3.1 |
| Application id | `org.gnucash.pocket.devel` (development flavor) |
| Build | `./gradlew assembleDevelopmentDebug` with the upstream Gradle wrapper 9.7.1, Java 21, Android `compileSdk 37` |

The job `.github/workflows/android-build.yml` under `gnucash-pocket` fetches exactly the pinned
commit from upstream, checks the commit hash, builds the APK, copies the APK and license, writes
the README, makes `SHA256SUMS`, and uploads the folder. The same workflow still builds Aera Mobile
in the separate `build` job and uploads `aera-android`.

To build by hand on a machine with Java 21 and the Android SDK:

```bash
git clone https://github.com/GnuCash-Pocket/gnucash-android.git
cd gnucash-android
git checkout 3e8a9a976a0aa8d20c8d0edb1fe7c0dbaf950501
./gradlew assembleDevelopmentDebug --no-daemon
```

The APK is written under `app/build/outputs/apk/development/debug/`.

## Install and limits

1. Download `gnucash-pocket-android.zip` from an `android-build` workflow run and unzip it.
2. Check the APK with `sha256sum -c SHA256SUMS`.
3. Copy the APK to the phone, allow install from this source when asked, and open GnuCash.
4. Keep a backup of any data you enter.

Limits:

- The APK is a debug build signed with the upstream debug key. It is not a Play Store release.
- The app asks for network access for optional Dropbox and Nextcloud backup. It is a separate
  third-party app; review its source and permissions before installing.
- It is not integrated with Aera, the Aera sync pack, the `.aera` company file or the desktop
  GnuCash runtime bundle.
- It was not installed, opened or tested on a phone or emulator in this workspace. The upstream
  project's APK build step passes in its own CI, but its emulator instrumentation report step
  failed on the runs checked on 2026-12-20; that is not a test of this bundle.
- No Windows or macOS mobile build is made. The artifact expires after 90 days unless copied to a
  release or another location.
