# Kotlin Multiplatform apps for iOS, built on Linux

A Kotlin Multiplatform (or Compose Multiplatform) app ships its shared code to
iOS as a framework, which Gradle links only on a Mac: Kotlin/Native turns
Apple targets down on Linux and skips the link task. `build-framework.sh`
links that framework on Linux anyway, from the klibs Gradle does build, with
the toolchain and SDK `install-toolchain.sh` sets up. The Swift app around it
then builds like any other xtool package.

Verified 2026-11-05 on x86_64 (Arch container, Swift 6.4.1, iPhoneOS 27.1 SDK)
with a Compose Multiplatform app (Kotlin 2.4.21, Android and iOS targets): the
framework linked, embedded with its Compose resources, the app run on an
iPhone 11 Pro under iOS 27.

On Linux aarch64, for which JetBrains ships no Kotlin/Native, the script takes
the unofficial aarch64 build of [voize-gmbh/kotlin](https://github.com/voize-gmbh/kotlin/releases/tag/v2.4.21-linux-arm64)
(its distribution, LLVM and libffi, checked against SHA-256 digests pinned in
the script, since the release can be replaced; kept in `~/.cache/omarchy-apple-dev/kmp`), and Gradle builds the klibs with it,
told it runs on x86_64 (the Kotlin plugin turns native targets off on aarch64).
That build's Kotlin version (`KMP_ARM64_VERSION`, 2.4.21; `KMP_ARM64_RELEASE`
and `KMP_ARM64_SUMS`, a SHA256SUMS file you trust, for another release)
compiles and links, whatever the project's plugin version.
Verified 2026-11-08 on aarch64 (Arch, iPhoneOS 27.0 SDK): a static framework of
a project on Kotlin 2.4.21 linked, and the app around it built with
`xtool dev build` and was run on a device by hand.

## Use

```
./install-toolchain.sh                         # once, as for any app in this repo
# a JDK on the PATH; for a build with Android targets, the Android SDK sdk.dir points at
kmp/build-framework.sh /path/to/gradle/root --module :shared --dynamic --xcframework
```

It reads the framework the project declares (`binaries.framework` of the
`iosArm64` target: base name, static or not, exported modules, options,
Compose resources) through `ios-kmp.init.gradle`, and writes
`<module>/build/omarchy-kmp/ios_arm64/<Name>.framework` (`--out` elsewhere),
with `compose-resources/` next to it when the project has some, and
`<Name>.xcframework` with `--xcframework`. `--target ios_simulator_arm64`
links for the arm64 simulator (xcframework slice `ios-arm64-simulator`), and
`--target ios_x64` links for the x86_64 simulator (declared as `iosX64()` in
Gradle; xcframework slice `ios-x86_64-simulator`). The first run takes the iOS runtime of the macOS
Kotlin/Native distribution from Maven Central (about 300 MB, kept in
`~/.cache/omarchy-apple-dev/kmp`) and, on x86_64, LLVM and libffi for the host
from the JetBrains server the compiler uses (about 580 MB extracted, in the same
cache; each archive checked against a SHA-256 pinned in the script, for
Kotlin/Native 2.3 and 2.4, or against `KMP_X64_SUMS`, a SHA256SUMS file you
trust, for another version: an archive with no digest is not fetched); the link
itself takes a few minutes. An existing cache without `ios_x64` downloads the
archive once more the first time `ios_x64` is requested.

- The build is optimized and has no debug info: the Linux LLVM asserts on the
  debug info of Apple targets.
- A failed step (download, extraction, link, copy of the resources, xcframework)
  stops with a non-zero status; the iOS runtime is cached only once it is
  extracted complete. `tests/kmp-framework/run.sh` checks these paths offline.
- `--dynamic` links a dynamic framework even when the project declares a
  static one. `swift build` loads every member of a static archive
  (`-all_load` of the toolset), and the static framework of a Compose
  Multiplatform app carries some Skia objects twice: it then fails on
  duplicate symbols. A dynamic one links and is embedded in `Frameworks/`.

## The app around it

The Xcode project of the app links the framework with `OTHER_LDFLAGS` /
`FRAMEWORK_SEARCH_PATHS` and a run-script phase calling Gradle, which
`tools/xcodeproj2xtool.py` does not carry over. After converting it, declare
the framework as a binary target of the package:

```
python3 tools/xcodeproj2xtool.py iosApp/App.xcodeproj --out omarchy-xtool
mkdir -p omarchy-xtool/Frameworks
cp -a <module>/build/omarchy-kmp/ios_arm64/Shared.xcframework omarchy-xtool/Frameworks/
```

```swift
// omarchy-xtool/Package.swift: in targets, and in the app target's dependencies
.binaryTarget(name: "Shared", path: "Frameworks/Shared.xcframework"),
.target(name: "App", dependencies: ["Shared", ...], ...)
```

A project described by an XcodeGen `project.yml` needs its `.xcodeproj`
generated first (`xcodegen generate`, XcodeGen builds on Linux with
`swift build -c release --product xcodegen`).

Then build, and put the Compose resources where Compose Multiplatform reads
them, `compose-resources/` at the root of the `.app`, before signing:

```
cd omarchy-xtool
CONFIGURATION=debug ../ship.sh --device
cp -a ../<module>/build/omarchy-kmp/ios_arm64/compose-resources xtool/App.app/
```

Sign and install as for any app: `xtool install xtool/App.app`, or
`tools/sign-dev.sh` and `pymobiledevice3 apps install`. `tools/sign-dev.sh`
signs the framework in `Frameworks/` with the app.

Compose Multiplatform checks `CADisableMinimumFrameDurationOnPhone` in the
app's `Info.plist` at launch (`PlistSanityCheck`) and stops the app without
it: keep it in the project's `Info.plist`, which the converter carries over.

## One step: `kmp/build-app.sh`

`kmp/build-app.sh` does the steps above in one command, for the simulator or a
device: it links the framework (`--dynamic --xcframework`) only when a source
of the Gradle build is newer than it (`KMP_FORCE=1` always links), copies it
to `Frameworks/`, builds the app with `ship.sh --simulator` (or `--device`)
and copies the Compose resources into the `.app`. The app's `xtool.env` says
where the Gradle build is:

```
# <app>/xtool.env
KMP_GRADLE_ROOT=..      # the Gradle root (has gradlew), relative to the app
KMP_MODULE=:shared      # the module declaring binaries.framework
KMP_FRAMEWORK=Shared    # the framework's base name
```

```
cd iosApp
../../omarchy-apple-dev/kmp/build-app.sh --simulator   # xtool/<App>.app for the iOS Simulator
../../omarchy-apple-dev/kmp/build-app.sh --device      # for an iPhone; then xtool install
```

x86Sim's `x86sim dev build` / `dev run` take such a project as it is: an
xtool project whose `xtool.env` sets `KMP_GRADLE_ROOT` is built with this
script.

Verified 2026-11-25 on x86_64 (Arch, JDK 27, Gradle 9.9.2, Kotlin 2.4.21,
Compose Multiplatform 1.12.2, iPhoneSimulator 27.2 SDK): a Compose
Multiplatform counter (x86Sim's `tests/dev/kmp/ComposeCounter`) linked for
`ios_simulator_arm64`, built and run on an x86Sim iPhone 17 (iOS 27.2): its
Compose UI in the accessibility snapshot, a tap on its button updating it.
Nothing is needed from a Mac.
