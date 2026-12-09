# Changelog

## v0.4.10 - 2026-12-09

### xcodebuild runs test and build-for-testing on the stand-in, as Xcode 27.2

- `linux-bin/xcodebuild` runs `test`, `build-for-testing` and `test-without-building` through x86Sim
  the way Xcode runs them: a scheme's test action builds its bundle onto the destination's device with the test
  targets it would have run, a test plan's own options (order, repetitions, coverage, attachment lifetimes) land in
  every platform's `.xctestrun`, and `-only-testing` / `-skip-testing`, test-language and test-region selection,
  `-parallel-testing-enabled`, `-test-iterations`, `-retry-tests-on-failure`, `-run-tests-until-failure` and
  `-collect-test-diagnostics` pass to `x86sim test`.
- Packages build with Swift Build by default (`XCODEBUILD_PACKAGE_ENGINE=swiftpm` takes SwiftPM's own build), and
  the console, build log and failure endings are Xcode's — swbuild-events carries Apple's own lines around
  sweetpad's stand-ins, including the App Intents processors and codesign's "replacing existing signature".
- `-destination` and `-showdestinations` report the x86Sim devices as Xcode's simulators; a refused run names the
  project, scheme and plan the way Xcode refuses it (no matching destination, unknown test plan, unsupported
  deployment target). `-enableUndefinedBehaviorSanitizer YES` passes through while Address and Thread Sanitizer
  refuse with Xcode's reason. `-resultStreamPath` and `-enumerate-tests` work; a workspace wins over its project
  and `-resolvePackageDependencies` needs a container.

### Also

- tvOS, watchOS and visionOS builds run in full mode with simulators, `arm64_32` chained fixups, tvOS icons and
  Top Shelf (#214); `xcodeproj2xtool` reads `\n`, `\t` and `\U` escapes in pbxproj strings (#207); ibtool handles
  iPad-only and .NET storyboards with a fallback to sweetpad's (#211); a `@State` property named `where` builds
  (#210); `install-toolchain.sh` finds xtool's sign-in under `~/.config/xtool/data` (#209) and Route B copies
  without AppleDouble files (#223); curses compatibility searches lib64 (#208); `ship.sh --simulator` takes a
  device TRIPLE and simview demo outputs are git-ignored (#221).


### UI-test targets build on Linux

- The Darwin SDK keeps each platform's `Developer/Library/Xcode/Agents/XCTRunner.app` from Xcode.xip (xtool pin
  ac666cd). Swift Build makes every UI-test target's `<Target>-Runner.app` from it, as Xcode does, so a scheme with a
  UI-test target builds for testing. An SDK built before has no runner: rebuild it from the .xip
  (`XCODE_XIP=... install-toolchain.sh`), which the xcodebuild stand-in says when such a build fails.
- `linux-bin/xcodebuild build-for-testing` / `test` write the `.xctestrun` for tvOS, watchOS and visionOS simulator
  builds too (sweetpad's generator is iOS-only).
- The SDK's `ld64.lld` trampoline drops `-rpath=$ORIGIN` (xtool pin 275cc1a): SwiftPM adds that ELF form when it
  links a visionOS test bundle, and ld64.lld refused it, so `swift build --build-tests` failed for
  `arm64-apple-xros-simulator`. Like the runner, it needs the SDK rebuilt from the .xip.
- Debug builds use Xcode's previews engine (XOJIT): `linux-bin/xcodebuild` asks for `ENABLE_XOJIT_PREVIEWS=YES
  ENABLE_PREVIEWS=NO` unless the command line names either, so a Debug app is a stub plus `<Name>.debug.dylib` and
  `__preview.dylib`, as Xcode 27.2 builds it (checked on a Mac: Xcode splits even with `ENABLE_PREVIEWS = YES` in the
  project, not with `ENABLE_PREVIEWS=YES` or `ENABLE_XOJIT_PREVIEWS=NO` on the command line). sweetpad's
  dynamic-replacement previews left it in one binary, which also changed a UI test's timing.
- `-enableCodeCoverage YES`, or a scheme whose test action gathers coverage, builds the products with
  `CLANG_COVERAGE_MAPPING=YES` and runs `x86sim test --coverage` (coverage report in the result bundle directory).
- `-resultBundlePath R.xcresult` gets an Xcode result bundle (x86Sim's writer: xcresulttool and xccov read it), with
  `x86sim test`'s logs, junit.xml and results.json in `R.xcresult.x86sim/`; an existing path is refused, as by Xcode.
- `linux-bin/xcodebuild test` prints `** TEST SUCCEEDED **` / `** TEST FAILED **` once, as Xcode does: `x86sim test`'s
  report already ends with it, so the stand-in adds its own only when `x86sim test` stopped before its report.
- Checked with x86Sim's XCTestDemo (hosted unit, logic and UI tests): the Linux-built products give Apple's results
  on iPhone, Apple TV, Apple Watch and Vision Pro.

### `tools/build-project`: one entry point for every project kind

- `tools/build-project DIR [--kind K] [--platform ios|tvos|watchos|xros] [--simulator|--device] [--release]
  [--log FILE]` detects an app project's kind and runs every step its build needs, ending with `app: <path>`, or with
  `error: <one line>` and exit 1. `--detect DIR` prints the kind; `--describe DIR...` prints one JSON line per
  directory (kind, name, bundle id, the last build's .app).
- The build recipes x86Sim kept in its own `x86sim dev` code now live here, unchanged: Swift Build for Xcode
  projects (scheme from `-list -json`, `build/x86sim` derived data), `carthage bootstrap --use-xcframeworks
  --cache-builds`, `tuist generate`, `xcodegen generate`, npm/yarn/pnpm/bun install, `expo prebuild`, `pod install`
  and `tools/xcbuild.py` for React Native / Expo, and the Capacitor / Ionic / Cordova / NativeScript / Godot / Unity
  steps; xtool, KMP, .NET and Rust projects run `ship.sh`, `kmp/build-app.sh`, `dotnet/build.sh`, `rust/build.py`.
- `tests/test_build_project.py`: `--detect` on a fixture per kind, `--describe`, the refusals.

## v0.4.9 - 2026-11-30

### `asc.py` enables the capabilities the app requests

- `asc.py identity` now grants, on the bundle ID, every capability the
  app's entitlements request — Sign in with Apple, push, Associated
  Domains — instead of only App Groups, matching what Xcode's automatic
  signing does on the first build. An app that needs more than App
  Groups no longer stops in `capability_entitlements` for a manual
  portal visit (#192).
- The offline TEST identity profile gets the same grants, so `ship.sh`
  and `flutter/ship.sh` validation without `ASC_KEY_ID` no longer stops
  an app that requests push, Sign in with Apple or Associated Domains
  (#191).

### flutter: the Runner resources phase is packaged, and the no-extension ghost is gone

- `xcode_settings.py` gains `--resources` (every Copy Bundle Resources
  phase file, not only storyboards), and `build.sh` copies each into the
  bundle at its project path, keeping `X.lproj` directories so localized
  `InfoPlist.strings` land in their locale directory as Xcode assembles
  them (#186, #193).
- A plan with no extensions left a bare newline in `exts`, which created
  an empty PlugIns directory and leaked the platform string into the
  dSYM pass ("no dSYM for 15.0.appex"). The parsed extension list is
  whitespace-stripped so the empty case is truly empty (#187, #193).
- `build.sh` detects the transitive Linux-manifest failure mode (a
  package gating its target on `canImport(Darwin)` picks the Linux
  branch on the build host) and prints the editable-copy override hint;
  the README documents the verified flow (#185, #193).

### host-manifests: transitive checkouts get the build-host rewrite too

- A transitive dependency whose `Package.swift` tests the build host
  (Turf 4.0.0 under MapboxCommon selects its binary target under
  `#if canImport(Darwin)`) was reported and left as is, so the manifest
  still answered for Linux on the cross-build host and the Darwin
  branch was never selected. The rewrite phase now copies a resolved
  transitive checkout into `.host-manifests/<name>` and answers its host
  tests as on a Mac — binary URLs and checksums kept — and declares it
  by path in the root manifest (#215, fixes #185).

### kmp: Compose resources of dependency modules are bundled

- `ios-kmp.init.gradle` takes Compose resources from
  `<target>AggregateResources`, which also collects those of the modules
  and libraries the project depends on, instead of
  `assemble<Target>MainResources`, which has only the project's own.
  When the plugin has no aggregate task, the previous task and
  directory are used (#190, fixes #189).

### ibtool: the `retina6_12` storyboard device is known

- `tools/ibtool` gains `retina6_12` (393×852 pt): Xcode's storyboard
  device ID for the 6.1" iPhone 14 Pro / 15 / 15 Pro / 16, emitted by
  default in Expo's `SplashScreen.storyboard`. Without it `ibtool`
  aborts with `device 'retina6_12' unsupported` (#188).

### tvOS, watchOS and visionOS (pins not included)

- These entries need commits in forks that `install-toolchain.sh` does not pin here: x86sim/xtool branch `omarchy-platforms` (`b0ab538`, on top of `7cc56c3`), x86sim/darwin-tools-linux-llvm `v1.1.0-x86sim.2` (lld arm64_32 chained fixups, x86sim/llvm-project `2a0358b`) and x86sim/AssetKit `604aad4` (on top of `d797d6e`). With the current pins the SDK has iOS only and these tests skip or fail.

### Simulator builds for tvOS, watchOS and visionOS; watch-only apps

- The SDK carries the AppleTVSimulator, WatchSimulator and XRSimulator platforms, and xtool builds for `arm64-apple-tvos-simulator`, `arm64-apple-watchos-simulator` and `arm64-apple-xros-simulator` (needs x86sim/xtool `b0ab538`, SDK stamp `epoch=6`). The installer puts actool, ibtool, xcstringstool and momc into every simulator platform; the iPhone simulator had none before.
- A watch app with no companion iPhone app gets `WKWatchOnly` and not `WKRunsIndependentlyOfCompanionApp` (installd refuses both together); signing one embedded as `Watch/<Name>.app` sets its `WKCompanionAppBundleIdentifier` to the iPhone app's final identifier and swaps `WKWatchOnly` for `WKRunsIndependentlyOfCompanionApp`. xtool wrote `WKRunsIndependentlyOfCompanionApp`, and installd refused the app ("must specify the key WKCompanionAppBundleIdentifier").
- `xtool sign --udid UDID [--device-name NAME]` registers a device with the team before signing, for devices reached only over the network; signing provisions a companion watch app (`Watch/<Name>.app`) like an extension.
- `tests/simulators/run.sh` builds one SwiftUI app for the four simulator targets and checks the platform keys.

### tvOS app icons and Top Shelf; `xtool sign`; Apple TV installs without sudo

- The Linux `actool` compiles tvOS `.brandassets`: the layered App Icon (image stack with its layer images, flattened image and radiosity image), the App Store icon (idiom `marketing`) and the Top Shelf images, and writes `CFBundlePrimaryIcon` and `TVTopShelfImage` into the partial Info.plist. Needs x86sim/AssetKit `604aad4` (branch `omarchy/tvos-brandassets`, a fast-forward of `d797d6e`). Before, the set was skipped ("not supported by AssetKit") and tvOS apps had a blank icon and no Top Shelf image.
  - Compared with Apple's actool 27.2: the same renditions, keys, CSI headers and metadata blocks, byte for byte; pixel bodies and identifier values differ (AssetKit hashes names differently). Apple's `assetutil --validate-file` accepts the output. The radiosity image is a blurred, padded copy of the flattened image in AssetKit's encoding, not Apple's.
  - `tests/actool-tvos-brandassets/run.sh` compiles a two-layer stack and compares it with Apple's output.
  - A layer image AssetKit cannot decode (JPEG, HEIC) keeps the stack and layers but gets no flattened or radiosity image, instead of failing the catalog; `CFBundlePrimaryIcon` only names a stack that was written; brand assets compile for tvOS only, as Apple's actool.
- `tools/compile-app-icon.sh` (ship.sh step 3, device-run.sh) takes the platform from the built app, so tvOS, watchOS and visionOS icons compile for their platform, and it finds `.brandassets` sets. `ship.sh` takes `TRIPLE` (e.g. `arm64-apple-tvos`).
- `xtool sign APP` (x86sim/xtool `b957645`) signs a built app for development without a device connection, for apps installed another way.
- `tools/systemd/pymobiledevice3-tunneld.service.in` and docs/OTHER-PLATFORMS.md: a root `tunneld` service so Apple TV installs and launches run without sudo.
- Checked on an Apple TV 4K (tvOS 27): SmartTube built with `TRIPLE=arm64-apple-tvos ship.sh --device`, signed with `xtool sign` as `com.designgears.smarttube`, installed over the Xcode-built app through `tunneld` as a normal user (its sign-in and history stayed) and launched with `developer dvt launch`. The home-screen icon was not checked on screen.

### Bundle IDs as written; tvOS actool flags

- xtool (x86sim/xtool `6a0f696`) registers bundle IDs as the project writes them, as Xcode does. Before, every ID got xtool's `XTL-<id>.` prefix, so a Linux build of an app installed next to the Xcode-built one, as a second app with its own data, instead of replacing it. The app decides once and its extensions follow: the exact ID when the team has it (for example registered by Xcode) or has neither form; the prefixed ID when only that one is registered (an app installed by xtool before keeps its identity); the prefix when Apple says the exact ID is not available (another team has it); other refusals, such as the free-team App ID limit, are reported with Apple's text. App groups follow the app: as written when registered or creatable, else an earlier xtool group (matched loosely, as before), else prefixed. An app that switches to the exact ID installs as a new app; the old `XTL-` one stays on the device with its data. `XTOOL_PREFIX_IDS=1` restores the old behavior.
- The Linux `actool` takes `--leaderboard-identifier-prefix` and `--leaderboard-set-identifier-prefix`, which SwiftBuild passes for tvOS targets. It read the prefix as a catalog path and crashed, so tvOS apps with an asset catalog did not build. Test: `tests/actool-tvos-flags/run.sh`.
- Checked: a tvOS release build of an app whose ID the free team registered through Xcode signed as `com.designgears.smarttube` with a tvOS development profile, without revoking a certificate.

### arm64_32 chained fixups for watchOS

- The SDK toolset comes from `x86sim/darwin-tools-linux-llvm` `v1.1.0-x86sim.2`: xtool-org's 1.1.0 with lld writing chained fixups (`DYLD_CHAINED_PTR_32`) for arm64_32, as ld64 does for watchOS 7 and later. Before, the arm64_32 slice of a watchOS app used dyld opcode fixups and lazy-binding stubs. Long gaps between pointers start a new chain in the page (multi-start pages); bind addends above 63 or below 0 go into the imports table. A segment with more chain starts than the 15-bit start index holds is an error that suggests `-no_fixup_chains`, as in ld64.
- Needs x86sim/xtool `5f9b29a` (SDK stamp `darwinTools=1.1.0-x86sim.2`).
- `tests/watchos-chained-fixups/run.sh` links two C tests (long gaps and addends; five pages with 124- and 128-byte spacing) with the SDK's lld and compares the decoded chains with ld64 27106.1's (Xcode 27.2). Apple's `dyld_info -fixups` reads both outputs identically. No watchOS app was run on a watch.

### tvOS, watchOS and visionOS apps in full mode

- `xtool dev build --triple arm64-apple-tvos`, `arm64_32-apple-watchos` and `arm64-apple-xros` build, package and (`--sign`) sign apps on Linux. Before, the SDK held only iPhoneOS, iPhoneSimulator and MacOSX, and xtool packaged everything as an iPhone app.
- Needs x86sim/xtool branch `omarchy-platforms` (`2c545ff`, on top of the pin `7cc56c3`): it copies the AppleTVOS, WatchOS and XROS platforms into the SDK, registers their triples, and packages each platform with the Info.plist keys, `DT*` keys and `PkgInfo` Xcode 27 writes. watchOS binaries are universal arm64_32 + arm64 like Xcode's (`llvm-lipo`). Apple TV apps get `TVOS_APP_DEVELOPMENT` profiles.
- The `ld64.lld` trampoline takes the SDK version for `LC_BUILD_VERSION` from `-syslibroot` (it recorded the deployment target before, on iOS too) and drops the Linux toolchain's back-deploy rpath.
- With that xtool the SDK stamp is `epoch=5`, so the installer rebuilds an older SDK from `XCODE_XIP` or `Xcode.app`. `install-toolchain.sh` installs actool, ibtool, xcstringstool and momc into the new platforms and applies the same build-setting patches as for iPhoneOS.
- Compared with Xcode 27.2 builds of the same app: [receipt](receipts/2026-11-18-tvos-watchos-visionos-parity.md). No app was installed on an Apple TV, Watch or Vision Pro.
### Fedora 45 install notes: libxml2 2.13 and an LLD `ld`

- `docs/DISTROS.md` gains a Fedora 45 (aarch64, Asahi) section: a full-mode
  install run inside a distrobox, so the host gets no build packages. It
  covers two Fedora 45 problems that stop the Swift 6.4 swift.org UBI 9
  toolchains (6.4.1 and 6.4.2 were run). The
  toolchain's `swift-build` and LLDB need `libxml2.so.2`, which Fedora's
  `libxml2_2.13` package provides. SwiftBuild cannot read binutils 2.47's
  `GNU ld version 2.47.20260726`, so every `swift build` fails with
  ``Could not parse output of `/usr/sbin/ld -version_details` as JSON``.
  Making Fedora's `ld.lld` the `ld` alternative fixes it, and `.build/out`
  must be deleted after a failed run because SwiftBuild caches the result.
  Receipt: `receipts/2026-11-23-fedora-45-asahi-distrobox.md`.

### Stale doc pointers removed

- The docs no longer point at the removed `FINDINGS.md`; each fact it
  referenced is stated where it is used (#178).

### Offline test coverage across the sdk-free tools

- A run of PRs fills the suite so a host with no Xcode SDK still checks
  most of the tree: `xcodeproj2xtool`'s pure helpers plus a gate on its
  self-test (#194), the flutter tool helpers and sdk-free plist tools
  (#195), `gen-shell-package` over a fixture app plus a gate on
  macho-align's self-test (#197), the ungated golden self-checks plus
  `keyorder` and `simview` (#198), macho-lint's per-image checks and
  host-manifests' helpers (#199), the `install_name_tool` shim over
  synthetic Mach-O (#200), the sdk-free overlay tools and `mkapp`
  (#201), `fill-team-prefix` (#202), the swift gen drivers, dumpgen
  parsers and `first_use_order` (#203), the sdk-free shims and small
  tools (#204), and the sdk-free shell entry points over stub tools
  (#205).

## v0.4.8 - 2026-11-24

### `p`, `po` and `expression` work in `device-run.sh --lldb`

- Swift expressions on the device failed on every Linux host: LLDB found no Xcode Swift
  resource dir for the iOS target (`HostInfoError`), fell back to its own Linux one, and
  stopped with `missing required module 'SwiftShims'` (or, with `target.sdk-path` set, a
  `malformed or corrupted precompiled file` from the Linux `CoreFoundation` module shadowing the
  SDK's). Only `frame variable` worked.
- New `tools/lldb-ios-shadow.sh` builds a shadow toolchain in
  `~/.cache/omarchy-apple-dev/lldb-ios/<hash>/`: `lldb` and `liblldb` from the toolchain (hard
  links, or copies when the cache is on another filesystem, as with btrfs subvolumes), with the
  darwin SDK's `XcodeDefault.xctoolchain/usr/lib/swift` as LLDB's Swift resource dir (it reads
  it from `<dir of liblldb.so>/swift`, symlinks resolved) plus the toolchain's `linux/` and
  `host/`. LLDB's Python package is mirrored with `_lldb.so` re-pointed at the shadow `liblldb`,
  so a copy is never mapped twice. A stamp written last (toolchain, SDK, `lldb`/`liblldb` size
  and mtime) decides reuse; any change, or a build that stopped early, rebuilds it in a temp
  dir that then replaces it, under `flock` so concurrent runs wait and reuse.
- `device-run.sh --lldb` (userspace tunnel path) runs that lldb and sets `target.sdk-path` to the
  iPhoneOS SDK. On an iPhone 15 with iOS 27.2.1: `p launches * 2` → `84`, `po greeting`,
  `expression -- greeting.uppercased()`. `LLDB_PLAIN=1` restores the old behaviour; if the
  script fails, a note is printed and the toolchain's lldb is used. `--sudo` is unchanged.
- `tests/lldb-ios-shadow/check.sh` (in `tests/run.sh`, 41 checks) covers the tree with stub files:
  layout, the Python link (with a decoy package), reuse, rebuilds (toolchain, SDK, lost stamp),
  copy mode, killed-build leftovers, and 8 concurrent runs with and without `flock`.
  Receipt: `receipts/2026-11-23-device-lldb-expressions.md`.

### Fedora 45 install notes: libxml2 2.13 and an LLD `ld`

- `docs/DISTROS.md` gains a Fedora 45 (aarch64, Asahi) section: a full-mode
  install run inside a distrobox, so the host gets no build packages. It
  covers two Fedora 45 problems that stop the Swift 6.4 swift.org UBI 9
  toolchains (6.4.1 and 6.4.2 were run). The
  toolchain's `swift-build` and LLDB need `libxml2.so.2`, which Fedora's
  `libxml2_2.13` package provides. SwiftBuild cannot read binutils 2.47's
  `GNU ld version 2.47.20260726`, so every `swift build` fails with
  ``Could not parse output of `/usr/sbin/ld -version_details` as JSON``.
  Making Fedora's `ld.lld` the `ld` alternative fixes it, and `.build/out`
  must be deleted after a failed run because SwiftBuild caches the result.
  Receipt: `receipts/2026-11-23-fedora-45-asahi-distrobox.md`.

## v0.4.7 — 2026-11-24

### Device builds carry the real SDK version

- `asc.py stamp-sdk` writes the actual SDK version into device builds instead
  of leaving the placeholder, and refuses a build whose stamp it cannot read
  back (#177).

### Standard xcarchive packaging

- `tools/xcarchive` packages a `.app` and its dSYMs into a standard
  `.xcarchive` with an Info.plist, so Xcode and third-party symbolication
  tools open it directly (#175).

### M6 install driver on macOS

- `m6-install` grew a public macOS-side driver: partition writing, image
  serving, ESP verification, and a hash-tool probe for the ESP test, with the
  trust boundary stated (#166, #167). The private `tools/m6-install` helper
  was removed (#168).

### weaklink refuses binaries that carry LC_LAZY_LOAD_DYLIB

- `flutter/tools/weaklink.py` now refuses (exit 1, no byte written) any
  slice whose load commands include an `LC_LAZY_LOAD_DYLIB` (0x20). The
  command takes no ordinal in the tool's dylib list, as before: dyld does
  not count it as a dependent dylib — `MachOFile::forEachDependentDylib`
  (`common/MachOFile.cpp`) enumerates exactly `LC_LOAD_DYLIB`,
  `LC_LOAD_WEAK_DYLIB`, `LC_REEXPORT_DYLIB` and `LC_LOAD_UPWARD_DYLIB`,
  and `LC_LAZY_LOAD_DYLIB` occurs nowhere in the dyld sources — so a lazy
  command cannot shift the ordinals of the imports that follow it. But
  the command is obsolete, and a linker that still emits it may number
  the imports in a way the tool's list cannot mirror, so the tool cannot
  verify an import's ordinal against the dylib load commands and refuses
  instead of guessing. The check runs for every slice before any write,
  so a fat binary with the command in one slice stays byte-identical
  too. `tests/test_weaklink.py` grows from twenty-six to twenty-nine
  tests: a lazy command before the strong dylibs is refused with the
  file unchanged, the same binary without it patches as before, and a
  lazy command in one slice of a fat binary refuses the whole file.

### weaklink downgrades the symbol imports of weak-linked frameworks

- `flutter/tools/weaklink.py` no longer stops at the load command. A weak
  `LC_LOAD_WEAK_DYLIB` alone did not stop the launch abort: any symbol
  still bound STRONGLY against the weak-linked framework aborts dyld at
  launch on every system where the framework is missing (field report
  for #116: four released builds of a Flutter app kept aborting on iOS 17
  and older; one strong bind into SwiftUICore remained, the
  `_$ss5NeverO7SwiftUI4ViewACWP` `Never: View` witness-table accessor,
  found with `ipsw` 3.1.745 and confirmed by a hand-written
  chained-fixups walker reading the `weak_import` bit, which `ipsw`
  does not display).
  The v0.4.3 note claiming the Sentry 9.x link closure binds no
  SwiftUICore imports was verified against one binary once and does not
  hold in general. The tool now reads the `LC_DYLD_CHAINED_FIXUPS`
  imports table and downgrades every strong import bound to a
  weak-linked framework to a weak import; the app must not rely on that
  framework's functionality on systems where it is absent.
- New `--weak-imports F1,F2,...` option names frameworks whose imports
  alone are downgraded, without touching their load commands; called
  with the option and no positional frameworks it patches imports only.
  `flutter/build.sh` takes the corresponding `WEAK_IMPORTS` env (spaces
  or commas, default empty) and applies it to the main executable
  (Runner) only — app extensions keep their real imports — and the
  `SwiftUICore` default of `WEAK_FRAMEWORKS` now applies only when the
  variable is unset (`${WEAK_FRAMEWORKS-SwiftUICore}`); an explicitly
  empty value stays empty and disables the load-command rewrite
  (before, `:-` restored the default for an empty value), so imports
  can be weakened without rewriting any load command. Import ordinals
  are resolved against the dylib load commands dyld itself counts
  (never `LC_ID_DYLIB`, never `LC_LAZY_LOAD_DYLIB`); per Apple's
  `mach-o/fixup-chains.h` the field is unsigned, so only 0 and the
  negative specials 0xF1..0xFF (0xFFF1..0xFFFF in the 16-bit field) —
  self, main executable, flat and weak lookup — pass through
  untouched, while 1..240 (1..65520) are library indexes and one past
  the list end is an error, not a silent skip. All three chained-imports
  formats from Apple's `mach-o/fixup-chains.h` are patched; on a real
  binary only format 1 was exercised — format 2 is covered by unit
  tests and an `llvm-otool -chained_fixups` cross-check, format 3 by
  unit tests and a decoder written from the header, because
  `llvm-otool` 19 does not print format-3 entries as the header defines
  them (it shows the `weak_import` bit under `name_offset` and derives
  `weak_import` from `name_offset` being non-zero). Classic
  dyld bind opcodes (`LC_DYLD_INFO`/`LC_DYLD_INFO_ONLY` with any
  non-zero bind table and no chained fixups) are refused with a non-zero
  exit instead of leaving imports unchecked, malformed chained-fixups
  blobs (blob or imports table out of bounds, unknown imports format or
  fixups version — like dyld, the tool accepts only fixups version 0)
  are rejected before any write, an unknown `--option` is a usage error
  (exit 2) instead of a positional framework, and input without an
  arm64 Mach-O slice (not a Mach-O, or a fat file of other architectures
  or with a truncated arch table) is an error instead of a silent no-op
  — a refused binary stays byte-identical.
- `tests/test_weaklink.py` grows from two to twenty-six real-CLI
  tests: the weak bit of all three chained-imports formats (format 2
  pinned to the header layout with an 8-bit ordinal and a 300 name
  offset), special ordinals in the 8-bit and the 16-bit field, the
  ordinal limits (130, 240, 0x8000 and 0xFFF0 are ordinary library
  indexes; 0xF1 and 0xFFF1 are the first specials, untouched and
  error-free past the list end; 0x00F1 in the 16-bit field is the
  ordinary index 241, one past a two-dylib list and an error, not the
  8-bit special), a fixups version other than 0 refused like dyld
  refuses it, an unknown `--option` rejected as usage without touching
  the file, a second run changing no bytes,
  `--weak-imports` alone leaving load commands strong, the classic-bind
  refusal (bind and lazy tables), garbage and wrong-architecture input,
  a truncated fat table, a fat binary with more than eight slices,
  malformed-input rejections, and the no-op output.

### Installer: python312 builds again when `openssl-3` does not exist

- The AUR `python312` (3.12.16-2), which Swift 6.4's LLDB links, depends on
  `openssl-3`. No Arch or AUR package has that name, so step 2 of
  `install-toolchain.sh` stopped with `could not find all required packages: openssl-3`.
- When no package provides `openssl-3`, the installer fetches the PKGBUILD,
  renames that dependency to `openssl` (core/openssl is OpenSSL 3), and builds
  it with `makepkg -si --asdeps`. When `openssl-3` is available, it installs
  through yay as before.

### `ship.sh --simulator`

- `ship.sh --simulator` builds the app for the iOS Simulator (`xtool dev build --triple
  arm64-apple-ios-simulator`) and lays it out as `--device` does, without signing. The
  result installs into a booted simulator.
- `tools/compile-app-icon.sh` takes actool's `--platform` from `PLATFORM` (default
  `iphoneos`); `ship.sh --simulator` passes `iphonesimulator`.

### Icon Composer background fills of kind automatic-gradient

- `actool` (AssetKit) ignored an `icon.json` background of kind `automatic-gradient`
  (`{"automatic-gradient": "srgb:..."}`) and wrote the
  `system-light` and `system-dark` gradients in its place. iOS 26 draws the icon from
  the `IconImageStack`, so the icon showed a white-to-gray background in light mode and
  a gray one in dark mode. The flat icon images had the wrong background too.
- The AssetKit pin moves to joshuaswarren/AssetKit#6 (on `omarchy/mac-icon`, so it
  also brings the merged macOS `.icon` layout, AssetKit #2). It compiles the fill as
  Apple's actool 27.2 does: a named gradient with one stop, the source color, for
  each appearance that has the fill (light and tinted `Gradient-1`, dark `Gradient-2` for an icon with a
  dark specialization; a bare fill keeps `system-dark` in dark). The flat images use
  the source color as a plain background; Apple's automatic shading of it is not
  reproduced.

## v0.4.3

### asc.py publish: the post-upload release steps as an opt-in command

- `tools/asc.py publish IPA|APP NOTES_JSON` runs the release steps that `ship.sh --upload` leaves to the console, as a standalone opt-in command (`ship.sh` is unchanged): it finds the App Store version for the bundle's version string (creates it, `releaseType MANUAL`, when missing), attaches the uploaded build by build number — `VALID` and not expired; a build still processing stops with a plain message, rerun once TestFlight shows it `VALID` — and fills "What's New" in every existing store locale from a Play-style `release_notes.json` (`[{"language": "en-US", "text": ...}]`, the same file Google Play takes). It never submits a build for review: the last line says submission stays a manual step in App Store Connect, so the README's "never submits" line stays true for the whole pipeline.
- Locales map the way Play and the App Store disagree: exact match, then the Play alias (`he` → `iw`, `id` → `in`, `zh-Hans` → `zh-CN`, `zh-Hant` → `zh-TW`), then the base language (`nl-NL` → `nl`), then `en-US`, then `ru`; every store locale gets text or is reported as left empty, and notes locales no store localization uses are listed. Emoji are stripped from the notes (App Review rejects them; the Play original keeps them) — an entry that is empty once stripped is an error.
- The frozen-state trap is guarded: when the version string exists only in a state Apple has locked (IN_REVIEW and friends), `publish` stops with a plain message and a non-zero exit (it is `die`, so a script never reads the stop as success) instead of creating a duplicate version and dying on an opaque 409. Re-runs change nothing: a version already WAITING_FOR_REVIEW is left untouched, an already-attached matching build is reported, not re-attached, and up-to-date "What's New" text is skipped; an attached build with a different number than the bundle's is a hard error.
- `tests/test_asc_publish.py` runs the real `asc.py` command line with `call` replaced by a canned responder, so nothing touches the network and exit codes are real. Eight rows: the full create-attach-fill pass with per-locale mapping and emoji stripping, the mapping tail with the missing/unused locale reports, the emoji-only error, the frozen-state non-zero stop (asserted on the real exit code), the WAITING_FOR_REVIEW no-op re-run, the editable no-op re-run, the build-number mismatch and the usage line naming `publish`. Six mutants (alias step skipped, empty notes text not an error, frozen version returned instead of dying, build re-attached, WAITING_FOR_REVIEW return dropped, a review-submission PATCH added back) each fail the rows they name.

### xtool password login uses the provider user-agent

- The installer pins the six-file correction from xtool-org/xtool#406 while
  preserving the existing packaging and build-server fixes. GrandSlam requests
  use the user-agent returned with the anisette provider's client information.
- The SDK version stamp stays unchanged. This pin change does not sign in,
  install an app, or change stored credentials.

### Optional registration for a separately installed Tomacco frontend

- `tools/tomacco-frontend.py` adds explicit `enable`, `status`, `launch`, and
  `disable` commands for the evaluated Tomacco 1.0.0 x86_64 binaries. It checks
  both binary hashes at registration and before launch. It downloads and
  installs nothing, does not launch during registration, and leaves both
  existing toolchain install modes unchanged.
- Registration adds an application-menu entry and records its own file hash.
  Removal keeps the separate application, data, toolchain, SDKs and credentials.
  A changed or symlinked desktop entry is preserved.
- The supported upstream xtool project route retains the normal HOME and
  registration PATH. Tomacco's private toolkit, Flutter and store adapters
  are not integrated. Desktop rendering and end-to-end frontend use remain
  untested.
- Registration now publishes exclusive same-directory temporary files with
  permissions set before atomic replacement. A partial-write fault preserves
  the prior file. Interrupted config/menu publication records the original
  menu file's identity, timestamps, size and hash for recovery. A restored or
  rewritten old entry is preserved. No final config rewrite revokes ownership.
- Desktop commands now escape both the desktop string and Exec argument
  layers. Real GIO tests cover arguments and executable-script paths containing
  trailing or repeated backslashes, quotes, dollars and percent field codes.
  An isolated executable fixture checks launch routing, process replacement,
  exit status and unchanged HOME/XDG with the registered PATH. This is not a
  Tomacco UI or Apple/device qualification.

### asc.py states its cryptography requirement

- `tools/asc.py` needs `cryptography` 42 or later: `certificate()` and `make_test_profile()` read `Certificate.not_valid_after_utc`, which cryptography added in 42.0.0. On an older module a command would fail with an `AttributeError` in the middle of its work. Run as `identity` or `test-identity` (the only commands that reach those two functions), `asc.py` now checks the version first and stops with `asc.py: needs cryptography 42 or later (Certificate.not_valid_after_utc); this python has 41.0.7. Upgrade it: <python> -m pip install -U cryptography`. The check is in the command-line block and covers those two commands only, so `validate`, `stamp`, `frameworks`, `given-identity` and `upload`, `provision-dev.py`, `provision-mac.py` and the tests that import `asc` as a module behave as before on an older module.
- The README's dependency table lists `cryptography` 42 or later. The installer's `pip install pymobiledevice3` pulls it in as a dependency; this change does not touch the installer.
- `tests/test_asc_cryptography.py` runs the real `asc.py` as a command with `cryptography.__version__` set to 41.0.7 and checks, for `identity` and `test-identity`, the message and the absence of a traceback, and, for the other five commands, that the check does not stop them; checks that the installed version passes; and checks the version strings 42.0.0, 42.0.0rc1, 43.0.0.dev1, 50.0.1 (accepted) and 41.0.7, 41.0.0.dev0, 7.2 (refused). Five mutants (call dropped, every command guarded, only `test-identity` guarded, minor version compared, 42 refused) are each caught.
- `tests/asc/appex-seal.py` compares the major version only, so a version string such as `42.0rc1` cannot crash it.

### weaklink writes the real weak load command

- `flutter/tools/weaklink.py` flipped LC_LOAD_DYLIB to LC_LOAD_WEAK_DYLIB by writing cmd `0x18` — without the `LC_REQ_DYLD` bit the value is not a load command at all, and App Store upload rejected such an ipa with ITMS-91032 ("Invalid executable ... contains an invalid load command"). The command is `0x80000018`; the flip now writes that, touches nothing but the cmd field, and a second run is a no-op. Also verified on a real sentry-cocoa 9.x link: no chained-fixups import binds to SwiftUICore (the framework arrives by autolink alone), so the weak command leaves no strong imports behind and matches the shape Xcode-16-built apps ship.
- The weak-link tool now finishes parsing all selected slices before writing
  any load command. A later parse error returns nonzero and leaves the input
  bytes unchanged. Real CLI tests cover a truncated later command, the valid
  command-only rewrite and a second run with no changes.

### Flutter builds carry the app extensions the Runner embeds

- `flutter/build.sh` builds and embeds the extension targets the Runner's dependencies reach (WidgetKit widgets, share and friends), which a Mac build puts in `PlugIns/` and the Linux build left out: an app's home widgets vanished with it. The new `flutter/tools/gen-extensions.py` reads the extension targets out of `Runner.xcodeproj` (through `tools/xcodeproj2xtool.py`'s parser, Sources phases and Xcode 16 synchronized folders alike) and writes a second SwiftPM package beside the shell one: one executable target per extension, linked the way Xcode links an extension (entry point `_NSExtensionMain`, which Foundation implements; rpaths to the app's `Frameworks`), plus each extension's `Info.plist` as `GENERATE_INFOPLIST_FILE = YES` produces it, merged with the target's own plist. `build.sh` compiles the package, runs each extension's asset catalogs through `actool` and its string catalogs through `tools/xcstringstool`, and assembles `PlugIns/<name>.appex` with `PkgInfo` and the target's loose resources. Versions come from the target's own `MARKETING_VERSION`/`CURRENT_PROJECT_VERSION`, as Xcode writes them; `asc.py stamp` already aligns them with the app's for the App Store path (ITMS-90473). Each extension also gets a dSYM in `build/ios-linux/dSYMs`. An extension without Swift sources is skipped with a warning; an unresolved `$(VAR)` in the bundle id or a missing `INFOPLIST_FILE` stops the build; extensions needing packages of their own are not supported yet.
- `flutter/ship.sh` signs every `PlugIns/*.appex` inside-out, with the per-bundle entitlements `asc.py identity` already writes for extension bundle ids, before signing the app. `sign-dev.sh` already signed extensions (one dev profile per bundle id, so `provision-dev.py --bundle-id` now lists the extension ids too).
- `flutter/tools/xcode_settings.py` gains a target name: `Settings(ios_dir, configuration, target_name)` and a `find_target` that, unlike `Generator.pick_target`, also finds extension targets. The default stays the Runner.
- `flutter/tools/gen-extensions.py --self-test` plans a synthetic project (synchronized folder with an `Info.plist` membership exception, one extension, one without Swift sources) and checks the package, the plan and the Info.plist; `tests/run.sh` runs it.
- An extension whose `GENERATE_INFOPLIST_FILE` is `NO` ships its own `Info.plist`, and the build expands the `$(VAR)`s in it. `gen-extensions.py` kept them literal (`CFBundleIdentifier = $(PRODUCT_BUNDLE_IDENTIFIER)`, `CFBundleExecutable = $(EXECUTABLE_NAME)`, a principal class `$(PRODUCT_MODULE_NAME).X`). It now expands every string value, nested ones too, from the target's build settings, with the defaults `tools/xcodeproj2xtool.py` uses for plists: `PRODUCT_NAME`, `EXECUTABLE_NAME`, `PRODUCT_MODULE_NAME` (a C identifier), `DEVELOPMENT_LANGUAGE` (the project's `developmentRegion`, else `en`) and `PRODUCT_BUNDLE_PACKAGE_TYPE` (`XPC!`). `$(AppIdentifierPrefix)` and `$(TeamIdentifierPrefix)` stay, because `fill-team-prefix.py` fills them at ship time. A name no setting defines, or a `$(NAME:modifier)` form, stops the build and names the extension. The self-test has a static-plist case and eight mutants, each caught.

### A signed-app fixture for the profile, seal and extension checks

- `tests/asc/appex-seal.py` runs the signing steps of `ship.sh` (test identity, then `rcodesign` on the extension and the app) on a synthetic app with one app extension, packages the `.ipa` and runs `asc.py validate` on it. Before, the profile, seal and extension paths of `validate` ran only on real apps, because `tests/asc/golden-validate.py` uses an unsigned app and a stub `rcodesign`. Seven rows: the clean case with all eleven extension lines `ok`; then an edited extension `Info.plist`, a file added to the extension, a changed extension executable, the app's profile put in the extension, an edited app `Info.plist` (the extension's seal stays `ok`) and a deleted app profile each fail the line they should. Three mutants (skip the extensions, always pass either sealed-hash check) fail the rows they name.
- The test skips with exit 0 when `rcodesign` is missing or `cryptography` is missing or older than 42 (`tools/asc.py` reads `not_valid_after_utc`, added in 42), so `ubuntu-latest` skips it and it runs on a host that has `rcodesign`. It signs with `--timestamp-url none`, so it needs no network; `ship.sh` signs with Apple's timestamp server. The fixture has no asset catalog, so the two `Assets.car` lines fail on every row and the rows ignore them.

### Signing with a given identity and profile

- `flutter/ship.sh` signs with an Apple Distribution identity and an App Store profile it is given when `ASC_PROFILE` is set, with `ASC_SIGNING_KEY` (the path of the PEM private key file) and `ASC_SIGNING_CERT` (the path of its certificate, DER). The new `asc.py given-identity` makes no App Store Connect call and creates no certificate, so a build machine needs neither the API key nor a certificate of its own; before, `asc.py identity` made one per machine, and a team with three machines hit Apple's limit of distribution certificates. The profile must be for the app's bundle id, in the export options' team, and list the certificate, and the key must be the certificate's. An app with extensions is refused, since each extension needs a profile of its own. `ASC_PROFILE` wins over `ASC_KEY_ID`; `--upload` still needs the API key.
- A value that is not a readable file (the key text put in `ASC_SIGNING_KEY` instead of its path, say) stops signing with `ASC_SIGNING_KEY must be the path of a readable file (…); the value is not shown`. Before, the read error's traceback printed the value, so the private key could reach stderr and CI logs.
- `tests/test_given_identity.py` covers the rules offline, with four mutants (a real key pair check runs when `cryptography` is installed); row 8 puts PEM text in `ASC_SIGNING_KEY` and checks the message does not contain it; `tests/flutter-ship/run.sh` row 8 checks that `ship.sh` picks it. Not yet run in a full build.
- The key and certificate links in `ship-signing` could destroy the key. `given-identity` gave the installer the paths it was given, and the installer unlinked `ship-signing/key.pem` and `cert.der` before linking them. If `ASC_SIGNING_KEY` or `ASC_SIGNING_CERT` was that very file, the key was deleted and the link pointed at itself; a second run over the links of the first left links that pointed at themselves (the key itself stayed where it was); and a relative path (`key.pem` in the working directory) became a link that resolved against `ship-signing` and looped. Now the links are absolute, a destination that already is the given file is left alone, a link to something else is replaced, and a regular file that is not the given key or certificate stops the run with its path, replaced by nothing. This is in the shared installer, so `identity` and `test-identity` follow the same rules: they used to replace such a regular file silently. `tests/test_given_identity_install.py` runs the real installer on a real key, certificate and profile (the earlier tests stub it), with three mutants.

### App icon set and storyboards per configuration

- `flutter/build.sh` passed `--app-icon AppIcon` to actool whatever the configuration. It now passes the configuration's `ASSETCATALOG_COMPILER_APPICON_NAME`, expanded (flutter_flavorizr writes `$(ASSET_PREFIX)AppIcon`, one set per flavor). A set the name points at that is not in `ios/Runner/Assets.xcassets` stops the build. A set that lists several sizes builds, with a warning: App Store processing hung on such a set with no error. Flutter's template set lists every size, so the stock template now prints that warning. An empty name builds with no icon, as in Xcode, with a warning.
- Storyboards were the `ios/Runner/Base.lproj/*.storyboard` files. They are now the ones the Runner target's Copy Bundle Resources phase lists (`xcode_settings.py --storyboards`, through `tools/xcodeproj2xtool.py`'s `phase_files`), so a per-flavor launch screen outside `Base.lproj` (flutter_native_splash writes one) is compiled. As in Xcode, a localized storyboard is compiled inside its `X.lproj` and lands there, and one that is not localized lands at the bundle root. Compiling inside `X.lproj` makes the Linux ibtool write a storyboard's strings as localizable, as Apple's does; Flutter's two template storyboards come out byte for byte as before.
- When `Info.plist`'s `UILaunchStoryboardName` (after expansion, so per configuration) names no compiled storyboard, the build stops instead of shipping an app that launches to a black screen.
- `tests/flutter-assets/run.sh` runs the three blocks from `build.sh` with the real `xcode_settings.py` and `tools/ibtool` on the stock and flavored fixtures, with four mutants; row 5 compares the stock storyboards with what the old glob built. The fixtures gained the template's storyboards, `Info.plist` and icon set manifests (no PNGs). Run on macOS and in a Debian trixie container (`tests/run.sh`); not run in a full build, and actool was not run on a per-flavor set.

### Entitlements per configuration

- `flutter/ship.sh` requested capabilities only from `ASC_ENTITLEMENTS_PATH`. When that is unset, it now uses the `CODE_SIGN_ENTITLEMENTS` file of the configuration `flutter/build.sh` built, as Xcode signs with it: `build.sh` records the configuration in `build/ios-linux/configuration`, and `ship.sh` reads the setting with `xcode_settings.py`, expanded (`$(SRCROOT)/…` works) and taken from `ios/`. With flavors, each flavor's file is used. A setting that names a missing file stops `ship.sh` before any step. `ASC_ENTITLEMENTS_PATH` still wins.
- What changes for an existing app: one whose Release configuration sets `CODE_SIGN_ENTITLEMENTS` now requests the push, Sign in with Apple and Associated Domains entries in that file, so its profile must grant them (signing fails closed otherwise, as with `ASC_ENTITLEMENTS_PATH`). Before, they were left out of the signature with no message. `asc.py` takes only concrete Associated Domains, so a file with `applinks:*.example.com` stops signing; set `ASC_ENTITLEMENTS_PATH` to a file without it. The stock template sets no entitlements and signs as before, as does a bundle built before `build.sh` recorded its configuration.
- `tests/flutter-ship/run.sh` rows 8-12 cover the flavor's file, `ASC_ENTITLEMENTS_PATH` winning, a `$(SRCROOT)` path, a missing file and no entitlements, with three mutants; `tests/flutter-configuration/run.sh` row 12 checks that `build.sh` records the configuration. Run on macOS and in a Debian trixie container (`tests/run.sh`); not run in a full build or against a real profile.

### Flavors and Dart entry points in Flutter builds

- `flutter/build.sh` reads `FLAVOR` and `TARGET`, the `flutter build ios --flavor` and `-t` options. `FLAVOR` picks the scheme and its Release configuration as Flutter 3.47.6 does (`XcodeProjectInfo.schemeFor` and `buildConfigurationFor`): the scheme is the flavor in sentence case, else the one scheme equal to it ignoring case; the configuration is `Release-<scheme>` ignoring case, else the one whose name contains both "release" and the scheme. No scheme, or none or several configurations, stops the build with the schemes and configurations the project has. Flutter falls back to plain Release with a warning when no configuration matches; this stops instead, since the flavor's bundle id and display name would be lost. The bundle id, minimum iOS, device families and `Info.plist` values then come from that configuration (see "Build settings from the Release configuration").
- `flutter assemble` gets `-dFlavor=<scheme> -dConfiguration=<configuration>`, as Xcode's build phase passes them, so `appFlavor` and flavor-scoped assets work. On a Mac `appFlavor` comes from the configuration's scheme, so the scheme's spelling is passed; where it differs from `FLAVOR` (`prod` and a `Prod` scheme), the build warns, since a Mac would filter flavor-scoped assets by `FLAVOR` as typed.
- The Dart entry point is `TARGET`, else the configuration's `FLUTTER_TARGET` (flutter_flavorizr's xcconfigs set one per flavor), else `lib/main.dart`; a missing file stops the build. A configuration whose `INFOPLIST_FILE` is not `Runner/Info.plist` stops the build too, rather than building with the template's plist. Without `FLAVOR` and `TARGET` the `flutter assemble` call is the same as before.
- `tests/test_xcode_settings.py` rows 7-12 cover the matching on `tests/flutter-configuration/flavors` (written by `make-flavors.py` from the stock template: a flutter_flavorizr layout plus a capitalised scheme, a fuzzy match, two matches and none), with three mutants. `tests/flutter-configuration/run.sh` rows 5-11 run `build.sh`'s block with `FLAVOR` and `TARGET`, with three more mutants. Run on macOS and in a Debian trixie container (`tests/run.sh`); not run in a full build.

### Build settings from the Release configuration

- `flutter/build.sh` read the bundle id, minimum iOS and device families from the first matching line of `project.pbxproj`, whatever its configuration or target, and `flutter/tools/gen-info-plist.py` took the first value in the file for a `$(VAR)` in `Info.plist`. In a project with more configurations (flavors), that could be another configuration's bundle id, silently. Both now read the Runner target's Release configuration through the new `flutter/tools/xcode_settings.py`. It reads `project.pbxproj` with `tools/xcodeproj2xtool.py`'s parser (its `config_layers` takes the configuration name) and applies Xcode's order: the target's settings, then the target's xcconfig, then the project's settings, then the project's xcconfig, with `$(inherited)` taken from the level below and `$(VAR)`s expanded. The xcconfig rules are the ones in "Info.plist values from the app's own xcconfig" below (the reader moved into `xcode_settings.py`), and the xcconfig is the one the configuration names (`Flutter/Release.xcconfig` in Flutter's template).
- What changes for an existing project: only the Release configuration is read, so a value only Debug, Profile or the RunnerTests target set no longer leaks in, and a target's xcconfig now overrides a project-level build setting (before, any build setting won over every xcconfig). A Runner target without a Release configuration stops the build and lists the ones it has. The stock template reads the same values as before: `tests/test_xcode_settings.py` row 1 compares them with the old grep.
- `tests/test_xcode_settings.py` covers the stock template, the four levels, `$(inherited)`, the configuration name, a missing configuration and expansion, with three mutants. `tests/test_gen_info_plist.py` now runs on the `project.pbxproj` `flutter create` writes (Flutter 3.47.6, `tests/flutter-configuration/stock`) and adds four rows. `tests/flutter-configuration/run.sh` runs `build.sh`'s settings block on that template, with one mutant. Run on macOS and in a Debian trixie container (`tests/run.sh`); not run in a full build.

### Info.plist values from the app's own xcconfig

- `flutter/tools/gen-info-plist.py` expands `$(VAR)`s an app defines in an xcconfig that `ios/Flutter/Release.xcconfig` includes, such as the Google Sign-In client id and its reversed URL scheme. Before, they had no value and became empty strings, so `GIDClientID` and the URL scheme were blank and Google sign-in failed at run time. As in Xcode, `//` starts a comment and `$()` is empty (so `https:/$()/host` writes a URL), a later assignment wins, a missing `#include?` file is skipped, an include cycle is cut by file (so `./A.xcconfig` and a symlink count as `A.xcconfig`), a file included again later is read again, `$(inherited)` is dropped, and a build setting in the project overrides the xcconfig, even when it is empty. A setting that refers to itself (`A = $(A)`, or `A = $(B)` with `B = $(A)`) becomes empty with a warning; before, it stopped the tool with a `RecursionError`. An xcconfig that is not UTF-8 is read with replacement characters instead of stopping the tool. Conditional settings (`KEY[sdk=iphoneos*] = …`) are skipped; `flutter/README.md` lists this under Limits.
- `tests/test_gen_info_plist.py` covers includes, comments, precedence (including an empty project setting), an include cycle, value cycles, `$()`, a Latin-1 file and a conditional setting. Checked in a full build on x86_64 Arch: a real app's Google Sign-In ids came out filled in, the build reached VALID in App Store Connect, and sign-in worked from TestFlight.

### xtool installs again on a fresh machine

- `install-toolchain.sh` step 3 stopped with `install: cannot stat '…/libXADI.so'`. The xtool 1.23.0 pin (`f300489`, v0.4.1) no longer has XADI: xtool replaced it with Omnisette ("gsa: use macOS Omnisette", #380). The installer now copies `xtool` alone, then its Swift runtime libraries as before.
- A run that stopped there had already copied `xtool`, so the next run skipped the step and `xtool` failed with `libswiftCore.so: cannot open shared object file`. Step 3 now also rebuilds when `libswiftCore.so` is missing next to `xtool`, which repairs those installs without removing anything by hand.
- Checked on a fresh x86_64 Arch EC2 instance (Swift 6.4.1 from AUR `swift-bin`): a full install to the SDK step, and a re-run with only `xtool` left in the install directory.

### ibtool: smaller functions, same output

- Six functions of `tools/ibtool` that were over 100 lines are split into private helpers, called in the old order: `build_cell` (#93), `_prototype_archive` (#94), `_scene_nav_nib_ident` (#100), `build_table_view` (#101), `_scene_split_nib` (#102) and `_scene_view_nib` (#103). The output is unchanged. Each PR compared it with the golden nibs (`tools/ibtool --self-test`) and, byte for byte, on every iOS input in `tests/ibtool/src` before and after, with and without a module name. The PR for `_scene_view_nib` also deleted two pieces of dead code and creates one array after an outlet loop that creates no objects; it argues why the bytes cannot change.
- New tests pin the refusal messages and the output order of the functions above, which the golden corpus never reaches: `tests/test_ibtool_build_table_view.py`, `tests/test_ibtool_scene_nav_nib_ident.py`, `tests/test_ibtool_scene_split_nib.py` and `tests/test_ibtool_scene_view_nib.py` (#100 to #104). They pin what this tool writes, not what Apple's tool writes.
- `tests/run.sh` runs `tools/ibtool --self-test`, so CI compares the iOS golden nibs (#92).
- `tools/ips-symbolicate.py` reads the Mach-O `cputype` as unsigned, like its other header fields (#91). For arm64 the value is the same either way.

### provision-dev takes several devices

- `tools/provision-dev.py --udid` takes several UDIDs for one profile (#84). The receipt `receipts/2026-10-25-ipad-over-tailnet.md` records the first iPad run of the over-tailnet route.

### Documentation

- The README, `GETTING-STARTED.md`, and the guides under `docs/` are refreshed (#83).

## v0.4.2

### A stale Darwin SDK is rebuilt, not skipped

- After the xtool pin moved to 1.23.0 (v0.4.1), a Darwin SDK built by the older xtool stayed registered, and `xtool dev` stopped with "Darwin SDK is out of date, and was installed in 'slim' mode" (reported on issue #78). `install-toolchain.sh` step 6 skipped the SDK whenever `swift sdk list` showed `darwin`, and `--repair` re-registered the cached bundle without looking at it.
- Both now read the SDK stamp (`darwin-sdk-version.txt`) and compare it with `XTOOL_SDK_VERSION`, the stamp the pinned xtool writes. A stale SDK is rebuilt from `XCODE_XIP` or `~/xcode-apple-sdk-src/Xcode.app`. Without either, the script prints why and what to download, and exits 1. A stale cache is no longer re-registered by `--repair`.
- `tests/sdk-state/check.sh` runs the real step 6 and `--repair` blocks against stubs, with two mutants, and with `XTOOL_SRC` set compares `XTOOL_SDK_VERSION` with the pinned xtool source. Not run: a full installer run on Arch, or an SDK rebuild from a real `.xip`.
- When you move `XTOOL_SHA`, move `XTOOL_SDK_VERSION` with it. The test fails if they disagree and `XTOOL_SRC` is set.

## v0.4.1

### xtool 1.23.0 and the password login error

- The installer pins xtool 1.23.0 plus our ten fixes (`joshuaswarren/xtool`, branch `omarchy/1.23.0-fixes`, commit `f300489`). `xtool auth` in password mode no longer fails with `-80045` (issue #78). With a made-up Apple ID the old pin answered `-80045` and the new pin answers `-20970`. The installer was not re-run from scratch on Arch for this change.

### Dart split debug info and obfuscation in Flutter builds

- `flutter/build.sh` reads `SPLIT_DEBUG_INFO=<dir>` and `DART_OBFUSCATION=true`, the `flutter build --split-debug-info` and `--obfuscate` options. They reach `flutter assemble` as the `-dSplitDebugInfo` and `-dDartObfuscation` defines that Flutter's `xcode_backend.dart` passes on a Mac. `app.ios-arm64.symbols` lands in the directory for `flutter symbolize`. Obfuscation without a symbols directory stops the build, as in `flutter build`.
- `tests/flutter-dart-symbols/run.sh` checks the defines with the option block extracted from `build.sh`, with three mutants. Not yet run in a full build.

### Xcode export options for signing

- `ASC_EXPORT_OPTIONS` points `asc.py identity` (so `ship.sh`, `sdk-free/ship.sh` and any script that calls it) at an Xcode `ExportOptions.plist`. `method` must be `app-store-connect` or `app-store`; another method, or none (Xcode's default is `development`), stops signing before any App Store Connect call. `teamID` is checked against each profile's team. `signingCertificate` must name a distribution certificate or be the local certificate's SHA-1.
- `provisioningProfiles` (bundle id to profile name or UUID) picks existing active App Store profiles instead of the ones `asc.py` creates. A picked profile must be for the bundle id, wildcards included, and must list the local Apple Distribution certificate, since rcodesign signs with the local key. Keys that only steer Xcode's export are reported and ignored. `test-identity` checks the method only.
- `tests/test_export_options.py` covers the rules and the identity flow offline, with three mutants.

### Leaving frameworks out of a Flutter build

- `flutter/build.sh` reads `STRIP_FRAMEWORKS`, frameworks to leave out of the app (names without `.framework`, separated by spaces or commas). On a Mac this is an archive strip and an `xcodebuild -exportArchive`; here signing comes later, so `flutter/tools/strip-frameworks.py` removes the directories before `Runner.ipa` is zipped.
- The tool reads the load commands of every image left in the app, thin or fat, and refuses a framework that is still loaded through a non-weak `LC_LOAD_DYLIB`, `LC_REEXPORT_DYLIB` or `LC_LOAD_UPWARD_DYLIB`, naming the loader: dyld would stop the app at launch. A weak load is allowed, and a name that is not in the app is skipped. `tests/test_strip_frameworks.py` covers it with synthetic Mach-O images and three mutants.
- An empty field in `STRIP_FRAMEWORKS` (`A,,B`, `A B,`) is dropped instead of passed on: the tool refuses an empty name, so a trailing separator stopped the build. `tests/test_strip_frameworks.py` runs the parsing block from `build.sh` in bash to hold that.
- Framework checks now resolve `@loader_path` and `@executable_path` loads as well as `@rpath`. Each extension uses its own executable directory. Shared app frameworks are checked against every app and extension executable directory. Regression tests cover both missed load prefixes and shared framework dependencies.

### dSYMs for Flutter builds

- `flutter/build.sh` step 5 writes `build/ios-linux/dSYMs`, one dSYM per Mach-O image in the app, as an Xcode archive does: `App.framework` from `flutter assemble`, `Flutter.framework` from assemble's output or the engine's `Flutter.xcframework`, native assets from their build, Runner and the SwiftPM frameworks and dylibs from SwiftBuild's own dSYM or `dsymutil` on the unstripped product. Before, Runner was stripped and no dSYM was kept, so crashes in native code could not be symbolicated.
- An image with no debug map gets no dSYM and a warning that names it; the build still succeeds. `tests/flutter-dsyms/run.sh` runs the step extracted from `build.sh` on synthetic trees with a stub `dsymutil`, with three mutants. Not yet run in a full build.

### App Store signing for Flutter builds

- `flutter/ship.sh [--upload] <app>` takes the bundle `flutter/build.sh` left in `build/ios-linux/Payload` and runs the App Store steps on a copy: `asc.py stamp` with the build's own `CFBundleVersion` (or `BUILD_NUMBER`), `asc.py frameworks`, the Apple Distribution identity and App Store profile, team-prefix fill, rcodesign inside-out, `asc.py validate` and, with `--upload`, `asc.py upload`. It writes `build/ios-linux/Runner-store.ipa`. The built bundle is not changed.
- `tests/flutter-ship/run.sh` checks the order of the steps, their arguments, the untouched build, a read-only build and a bad team id, with stubbed python and rcodesign. No upload from this script has a receipt yet.

### Offline Assets.car check before any upload

- `tools/car_check.py` checks every `Assets.car` in an `.ipa`: the app, nested `*.bundle` directories, extensions and frameworks. It refuses a car with no renditions. It reads the BOM structure, compares each BITMAPKEYS descriptor with the value Apple derives from the asset's renditions, and compares the TVL row stride with the decoded size of each pixel chunk. It uses only the Python standard library.
- `tools/asc.py upload` runs the check first and stops before any App Store Connect call when a car fails. A direct `asc.py upload` is covered, not only `ship.sh`. `asc.py validate` reports each car as one check.
- The check is not Apple's validator. It matched `assetutil --validate-file` on 55 of 55 retained IceCubes cars. It is stricter in one direction: after `assetutil -U` it still flags retained cars that `assetutil` accepts, for a chunk whose decoded size does not match the TVL stride and for the empty car, so a flag is not an Apple rejection. See `tests/car/README.md`.

## v0.4.0

### Signing with requested capabilities

- Set `ASC_ENTITLEMENTS_PATH` to the app's requested entitlements plist when you run `ship.sh`. The signer copies the exact `applinks:` and `webcredentials:` Associated Domains values, never the profile's wildcard. An App Store profile grants the wildcard as the string `"*"`, and the signer accepts both that form and a list. Signing fails when the profile does not grant the requested domains.
- The same file can request push and Sign in with Apple. Push signs with the environment the profile grants. Sign in with Apple must be requested as `["Default"]` and is signed only when the profile grants `Default`, compared as a whole value. A missing grant stops the signing and names the capability to enable. Only the main app gets these values. Offline verification checks the signed values against the profile and the request. Tests with synthetic profiles are in `tests/test_associated_domains.py`. Not checked on a device: the README says to confirm the HTTPS callback on a signed device build.

### Resource layout in ship.sh

- Step 2 moves the app's `PrivacyInfo.xcprivacy` to the bundle root, next to the storyboards and nibs.
- `ROOT_RESOURCES` is opt-in. It takes space-separated patterns, for example `'*.lproj *.wav'`, and moves only the matching top-level entries of each resource bundle to the app root. It applies to the app and to each extension bundle. Unset, nothing else changes. `tests/ship-root-resources/run.sh` checks this on a synthetic bundle, with three mutants.

### Localized string symbols

- `tools/xcstrings_symbols.py` escapes Swift keywords with backticks, so a key such as `CONTINUE` gives a symbol that compiles. Keys that differ only in case or punctuation get no symbol, and the tool prints one warning per name. The strings stay in the compiled table. Covered by `tests/test_xcstrings_symbols.py`.

### simview M6: keys and text field focus

- The simview frame file gains `key` records (a USB keyboard usage number, page 7) and `text` records (one
  character), and the module gains `TextField` with focus, a caret, and optional `onSubmit`. A completed tap focuses
  a field, a tap elsewhere blurs, and keys with no focus are dropped with a warning line. `simview/test-m6.sh` runs
  seventeen rows and nine mutation checks; see `simview/TESTS-M6.md` and `receipts/2026-10-14-simview-m6.md`.
- The suite now also covers the button case of the end-inside rule: `focusbuttondemo` adds rows 14 to 17, so a
  button tap that lifts outside its target is proven to change neither focus nor state.

### Xcode version from a .xip

- `install-toolchain.sh` reads `Xcode.app/Contents/version.plist` from the `.xip` stream with
  `tools/xip_version.py` (Python standard library only) and records it next to the cached SDK, so `ship.sh`
  stamps `DTXcode` and `DTXcodeBuild` without `XCODE_VERSION` and `XCODE_BUILD`. A missing member or a
  malformed archive records nothing and keeps the old `XCODE_VERSION`/`XCODE_BUILD` message. Covered by
  `tests/test_xip_version.py`, which builds a synthetic `.xip` in the test.

### Tests

- `tests/run.sh` now runs every `tests/test_*.py` unittest file. Before, CI ran none of them, so
  `tests/test_associated_domains.py` and `tests/test_xcstrings_symbols.py` never ran there.

### Findings

- When linking a Rust static library into an xtool app, `ld64.lld` rejects duplicate symbols defined by C members in the archive and by `libclang_rt.ios.a`. An `llvm-ar` and `llvm-nm` filter can delete a member only when every symbol it defines is also defined in `libclang_rt.ios.a`. A user reported the issue; the filter was checked on scratch archives only.

### Venv repair

- `install-toolchain.sh` creates the pymobiledevice3 venv from the resolved interpreter path, not from a
  `latest` symlink, and both step 4 and `--repair` rebuild the venv when its packages no longer import. The
  rebuild removes only the venv directory after a path guard. Covered by stub tests in
  `tests/install-venv/run.sh`; see `receipts/2026-10-13-venv-resolve.md`.

### Device console

- `device-run.sh --rsd` and `--over-tailnet` take `--console [SECONDS]`. After the install it streams the
  app's own output, reports `running after N s: yes/no` and `fatal text seen: yes/no`, then stops the app.
  A fatal line is a report, not an error of the script. A stream from a running app through `--console`
  is not yet proven on a phone. Covered by stub tests in `tests/device-run-console/run.sh`; see
  `receipts/2026-10-12-device-run-console.md`.

### Crash symbolication

- `tools/ips-symbolicate.py` reads a pulled `.ips` crash report on Linux. It matches local Mach-O files by `LC_UUID` and resolves stripped frames from the symbol table. It prints the exception, the termination reason, and the backtraces of the faulting thread and the last exception. See `docs/CRASH-SYMBOLICATION.md` and `receipts/2026-10-12-ips-symbolicate.md`.
- Review fixes for the same tool: frames resolve only against symbols in sections flagged as holding machine instructions, so a data or STAB entry can no longer shadow the nearest function. A fat file can carry arm64 and arm64e slices, and the report UUID is matched against every slice. `swift-demangle` runs once per distinct symbol instead of once per frame. The section count is read from `nsects`, not from `maxprot`, so the last sections of a real library are not dropped. See `receipts/2026-10-12-ips-symbolicate-review.md`.
- `device-run.sh --rsd` and `--over-tailnet` take `--symbolicate [DIR]`. After the launch step it pulls the phone's crash reports and prints each pulled `.ips` through `tools/ips-symbolicate.py` with the app binary and its frameworks. No report for the app: a note and exit 0. A failed pull is the only error. The live run is not yet proven on a phone. Covered by stub tests in `tests/device-run-symbolicate/run.sh`; see `receipts/2026-10-12-device-run-symbolicate.md`.

## v0.3.0

### Simulation research and simview

- M5 adds scripted vertical scrolling. A scripted drag changes the `ScrollView` content offset in our own SwiftUI-like module. The offset clamps at the content bounds. A drag past eight points cancels the row tap.
- This is our scroll model. It does not match Apple's scroll implementation.
- `receipts/2026-10-11-simview-m5.md` records the measurements. The viewport is 390 by 844 points. The demo content is 1103 points high. The offset clamps at 259 points. A 200 point drag matched its golden image with 0 differing pixels.
- The M5 suite passed 7 test rows and 5 mutation checks. Fling, pinch, rotate, and keyboard input stay outside this milestone.

### Continuous integration

- A GitHub Actions workflow runs `bash tests/run.sh` on ubuntu-latest. It runs on pushes to main and on pull requests. The job gets read-only contents permission and no secrets.
- The runner has a Swift compiler, so the four simview suites run and pass there, about 90 seconds in all. Only `compile-golden.sh` skips, because it needs Apple's ibtool. On a host without a Swift compiler, each simview suite skips with exit 0. See `.github/workflows/tests.yml`.

### Tools and distros

- `device-run.sh` and the Flutter install step look up xtool, pymobiledevice3, and ipsw on `PATH`. The lookup runs only when the pinned path holds no executable file. The pinned path stays first when it is executable.
- The Darwin SDK registration check now matches the exact line `darwin`. A broken SDK bundle makes `swift sdk list` print a warning with the same word. The old substring match could wrongly pass on it. See `install-toolchain.sh`.
- `docs/DISTROS.md` adds a NixOS section. The section reports the flake author's own run. This repository holds no run record for it.

### React Native probe

- The abort listed under v0.2.0 happens with the first ipa's JS bundle (built from an older `App.tsx`) and not with a rebuild from the current `App.tsx`. The mechanism is not proven. The rebuild stayed running for 25 seconds in 5 of 5 phone launches. Nobody checked the screen. See `receipts/2026-10-12-rnprobe-stale-bundle.md`.

## v0.2.0

### Build routes

- The README separates no-Xcode and full-mode needs. No-Xcode needs Linux. It needs an iPhone to run apps and an Apple ID to sign them. Setup needs about 7 GB of temporary disk space.
- A run in an Ubuntu 24.04 container now has setup and build results.

### Device run and over-tailnet

- `device-run.sh --over-tailnet` installs and launches an app over the tailnet without a cable. Screenshot and system log need separate `pymobiledevice3` commands. Pair once over USB first. The phone needs Wi-Fi. Cellular-only access failed.
- One debugger run stopped at the app's `main` breakpoint. It took 220 seconds. Earlier tries did not stop there.

### Simulation research and simview

- M1 ran a small arm64 C program through the Linux loader on an arm64 Linux laptop. This proves the loader and its syscall shims. It does not prove Objective-C or Swift support.
- M2 draws a 390 by 844 frame on Linux. It compares the frame with a saved image. This checks one frame. The saved image is the goal.
- M3 adds scripted touch frames and hit testing. It updates `@State` and draws the frame again. It does not support scrolling, gestures, or windows.
- M4 adds a simulated navigation stack. Scripted actions push and pop screens. The recorded run passed seven test rows and five mutation checks.
- Simview uses our own SwiftUI-like module. It does not match Apple's renderer or navigation behavior. This is not full SwiftUI.
- The four stages add one capability at a time. Each stage has limits. All four run on Linux. None uses a Mac.

### React Native probe

- Seven phone launches with no debugger ended in the same abort. The five crash reports show an abort within one second of launch. The Hermes bundle loaded and ran. See `receipts/2026-10-11-rnprobe-launch.md`.
- React Native reported: "Failed to call into JavaScript module method RCTEventEmitter.receiveEvent(). Module has not been registered as callable." The cause is unknown.
- With a debugger attached from launch, the app was still running after 220 seconds. Nobody checked the screen.

### Documentation

- Added `docs/SIM-INPUT-MODEL.md` for scripted input and `docs/OVER-TAILNET.md` for remote device use. `docs/PHONE-NODE.md` is a parked note.
- Updated `docs/IOS-SIMULATION-LINUX.md` with host needs and M1 through M4 findings. `docs/DISTROS.md` links the Ubuntu run at `receipts/2026-10-09-ubuntu-2404.md`.
- The wider device-side SwiftUI declarations include `Color`, `Font`, `padding`, `List`, `ForEach`, and `NavigationLink`. None ran on a phone. The phone SwiftUI stubs do not export `NavigationStack`.

## v0.1.0

First tagged release of omarchy-apple-dev. It added Linux builds for iOS apps without Xcode. It added a portable toolchain, resource tools, project setup, Flutter support, and macOS builds. The release included app and device-run records. The first tag set a baseline.

Five of five files matched the same Xcode output in each of three metadata tests. Some other parts have device records and no offline test suite.
