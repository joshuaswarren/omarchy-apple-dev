#!/usr/bin/env bash
# Link the iOS framework of a Kotlin Multiplatform project on Linux.
#   kmp/build-framework.sh [project dir] [--module :path] [--target ios_arm64|ios_simulator_arm64|ios_x64]
#                          [--out dir] [--dynamic] [--xcframework]
#
# Gradle never links an Apple framework on Linux: Kotlin/Native turns Apple
# targets down when the host is not a Mac, and the link task is skipped. The
# klibs build fine though, and the compiler itself can link them once it
# believes it runs on a Mac and finds the Apple parts it expects:
#   - the iOS runtime of Kotlin/Native, which only its macOS distribution
#     carries: taken from Maven Central (about 300 MB, once) and added to a
#     copy of the Linux one (hard links, in ~/.cache/omarchy-apple-dev/kmp);
#   - LLVM and libffi for the host: the Linux ones, public, downloaded from the
#     JetBrains server the compiler uses, into its own data directory (by this
#     script: the compiler runs as on a Mac, and a JDK before 21 then fails its
#     first connection on jdk.net.MacOSXSocketOptions);
#   - the linker of Xcode: the ld64.lld of the SDK's toolset, behind a wrapper
#     named ld (lld picks its mode from the name it is called by); and its
#     libtool, for a static framework: llvm-libtool-darwin, which the toolset
#     ships as llvm-lib;
#   - the iOS SDK and the clang runtime of the darwin SDK install-toolchain.sh
#     builds from the Xcode .xip.
# KONAN_USE_INTERNAL_SERVER makes the compiler read the toolchain and the SDK
# from its properties instead of asking xcrun; with it, it looks for Xcode
# parts on a JetBrains server that is not public, so they are declared already
# extracted in the data directory and nothing is fetched from there. The build
# is optimized and carries no debug info, whatever the project asks: the Linux
# LLVM asserts on the debug info of Apple targets.
#
# What the framework is made of (base name, exported modules, options,
# Compose resources) comes from the project itself, through the Gradle init
# script ios-kmp.init.gradle next to this one. The app around it: kmp/README.md.
#
# Linux aarch64: JetBrains ships no Kotlin/Native for this host, and the
# Kotlin Gradle plugin turns every native target off on it. An unofficial
# aarch64 build (voize-gmbh/kotlin, KMP_ARM64_RELEASE) stands in: its
# distribution, LLVM and libffi are downloaded and checked against SHA-256
# digests pinned in this script (KMP_ARM64_PINNED); Gradle is told it runs on x86_64 (os.arch, set by
# ios-kmp.init.gradle in a fresh JVM, so --no-daemon) and builds the klibs with
# that distribution (kotlin.native.home); the link then runs it as on x86_64,
# with the aarch64 LLVM and libffi. Its Kotlin version (KMP_ARM64_VERSION) is
# the one used, whatever the project's plugin says.
#
# Each step checks its own result and returns non-zero on failure (|| return):
# the frameworks are linked in a `kmp_link ... || ...` list, where Bash turns
# errexit off for the whole call, so set -e alone would let a failed download
# or copy go on and report success.
set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
KMP_INIT="${KMP_INIT:-$here/ios-kmp.init.gradle}"
KMP_CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/omarchy-apple-dev/kmp"
# SwiftPM keeps Swift SDKs under $XDG_CONFIG_HOME/swiftpm when that is set, else ~/.swiftpm (as ship.sh).
SDKS="${XDG_CONFIG_HOME:+$XDG_CONFIG_HOME/swiftpm/swift-sdks}"
SDKS="${SDKS:-$HOME/.swiftpm/swift-sdks}"
XCFRAMEWORK=false
KMP_HOST="${KMP_HOST:-$(uname -m)}"
KMP_ARM64_VERSION="${KMP_ARM64_VERSION:-2.4.21}"
KMP_ARM64_RELEASE="${KMP_ARM64_RELEASE:-https://github.com/voize-gmbh/kotlin/releases/download/v$KMP_ARM64_VERSION-linux-arm64}"

log() { printf '\033[1m[kmp]\033[0m %s\n' "$*"; }
err() { echo "kmp: $*" >&2; }

kmp_usage() {
  cat <<'USAGE'
Usage: kmp/build-framework.sh [project dir] [--module :path] [--target ios_arm64|ios_simulator_arm64|ios_x64] [--out dir] [--dynamic] [--xcframework]

Links the iOS framework a Kotlin Multiplatform project declares
(binaries.framework), on Linux, from the klibs Gradle builds. The project
dir (the root of the Gradle build) defaults to the current one; --module
picks one project of the build (every one that declares a framework
otherwise); --target defaults to ios_arm64, a device; --out defaults to
<module>/build/omarchy-kmp/<target>; --dynamic links a dynamic framework
even when the project declares a static one: swift build loads every member
of a static archive (-all_load, from the toolset), which the static
framework of a Compose Multiplatform app does not survive (Skia objects
twice). --xcframework also wraps it as <Name>.xcframework, for a SwiftPM
binary target. Needs the SDK install-toolchain.sh builds and a JDK.
USAGE
}

# Gradle name of a Kotlin/Native target, and the platform of its SDK.
kmp_gradle_target() {
  case "$1" in
  ios_arm64) echo iosArm64 ;;
  ios_simulator_arm64) echo iosSimulatorArm64 ;;
  ios_x64) echo iosX64 ;;
  *) return 1 ;;
  esac
}

kmp_platform() {
  case "$1" in
  ios_arm64) echo iPhoneOS ;;
  ios_simulator_arm64 | ios_x64) echo iPhoneSimulator ;;
  esac
}

# SHA-256 of the aarch64 release files, pinned here: the release is mutable
# (its assets and SHA256SUMS can be replaced together), so its own SHA256SUMS
# proves integrity, not provenance. KMP_ARM64_SUMS, a SHA256SUMS file you
# trust, replaces this table (for another KMP_ARM64_VERSION).
KMP_ARM64_PINNED="2.4.21:
e7dfc692c1e0b1d0ad9ada67031a67b0544974ba77220445c21efc7949281ea3  kotlin-native-prebuilt-linux-aarch64-2.4.21.tar.gz
35e9a2566bf7cb44de427669d010117e98148ca5ea1a4ffef291218581d376a9  llvm-21-aarch64-linux-essentials-1.tar.gz
ad212a7541b98ed2a4ebb3b510f4cdebf2919b8b0cc9dd5a321558a5f4282b13  libffi-3.4.6-1-linux-aarch64.tar.gz"

# One file of the aarch64 release into $2, checked against its pinned SHA-256.
kmp_fetch() {
  local file="$1" dest="$2" sums sum
  if [ -n "${KMP_ARM64_SUMS:-}" ]; then
    sums="$(cat "$KMP_ARM64_SUMS")" || return 1
  elif [ "${KMP_ARM64_PINNED%%:*}" = "$KMP_ARM64_VERSION" ]; then
    sums="${KMP_ARM64_PINNED#*:}"
  else
    err "no pinned checksums for Kotlin/Native $KMP_ARM64_VERSION: set KMP_ARM64_SUMS to a SHA256SUMS file you trust"
    return 1
  fi
  sum="$(awk -v f="$file" '$2 == f { print $1 }' <<<"$sums")"
  if [ -z "$sum" ]; then
    err "no pinned checksum for $file"
    return 1
  fi
  if ! curl -fL --progress-bar -o "$dest" "$KMP_ARM64_RELEASE/$file" >&2 ||
    ! echo "$sum  $dest" | sha256sum -c --quiet - >&2; then
    rm -f "$dest"
    err "download of $file failed or does not match its pinned checksum: $KMP_ARM64_RELEASE"
    return 1
  fi
}

# The aarch64 Kotlin/Native distribution, extracted into the cache once and
# marked complete; prints its path.
kmp_arm64_home() {
  local version="$KMP_ARM64_VERSION" name home archive partial
  name="kotlin-native-prebuilt-linux-aarch64-$version"
  home="$KMP_CACHE/$name"
  if [ -f "$home/.omarchy-kmp-complete" ]; then
    echo "$home"
    return 0
  fi
  log "Kotlin/Native $version for Linux aarch64, unofficial build: $KMP_ARM64_RELEASE (about 200 MB, once)" >&2
  mkdir -p "$KMP_CACHE" || return 1
  archive="$KMP_CACHE/$name.tar.gz"
  partial="$KMP_CACHE/.$name.partial"
  rm -rf "$partial" && mkdir -p "$partial" || return 1
  kmp_fetch "$name.tar.gz" "$archive" || { rm -rf "$partial"; return 1; }
  if ! tar -xzf "$archive" --strip-components=1 -C "$partial" || [ ! -x "$partial/bin/kotlinc-native" ]; then
    rm -rf "$partial" "$archive"
    err "$name.tar.gz could not be extracted"
    return 1
  fi
  rm -f "$archive"
  touch "$partial/.omarchy-kmp-complete" || { rm -rf "$partial"; return 1; }
  rm -rf "$home" && mv "$partial" "$home" || { rm -rf "$partial"; return 1; }
  echo "$home"
}

# LLVM and libffi of the aarch64 release, which no JetBrains server hosts:
# each archive is downloaded and checked first, then extracted into the
# compiler's data directory and marked there as extracted.
kmp_arm64_deps() {
  local deps="$1/dependencies" dep
  shift
  for dep in "$@"; do
    grep -qx "$dep" "$deps/.extracted" 2>/dev/null && [ -d "$deps/$dep" ] && continue
    log "$dep, from $KMP_ARM64_RELEASE (once)"
    kmp_fetch "$dep.tar.gz" "$deps/$dep.tar.gz" || return 1
    rm -rf "${deps:?}/$dep" || return 1
    if ! tar -xzf "$deps/$dep.tar.gz" -C "$deps" || [ ! -d "$deps/$dep" ]; then
      rm -rf "${deps:?}/$dep" "$deps/$dep.tar.gz"
      err "$dep.tar.gz could not be extracted"
      return 1
    fi
    rm -f "$deps/$dep.tar.gz"
    echo "$dep" >>"$deps/.extracted" || return 1
  done
}

# SHA-256 of the x86_64 host archives the link needs (Kotlin/Native 2.3 and
# 2.4), pinned here and keyed by archive name. Computed from the archives the
# JetBrains server served on 2026-11-14. The LLVM values match the .sha256 the
# server keeps next to each archive; the libffi one is the digest of the served
# archive, not the one in the server's .sha256, which does not match it
# (6c97f0a4..., 2026-11-14). KMP_X64_SUMS, a SHA256SUMS file you trust,
# replaces this table (for the archives of another Kotlin/Native version).
KMP_X64_PINNED="bf4ea893243ed724ce8c31b9a4a43c51cbd92fdcc66f4f18e5670d1ae5d832c7  llvm-19-x86_64-linux-essentials-109.tar.gz
0b1f290214dd7ec20e2506210967e0ebd735cdefc3a3b4485bbccb439fa78e5b  llvm-21-x86_64-linux-essentials-116.tar.gz
9d817bbca098a2fa0f1d5a8b9e57674c30d100bb4c6aeceff18d8acc5b9f382c  libffi-3.2.1-2-linux-x86-64.tar.gz"

# LLVM and libffi for an x86_64 host, from the JetBrains server the compiler
# itself would use (dependenciesUrl and the <name>.default paths of
# konan.properties), checked against KMP_X64_PINNED (or KMP_X64_SUMS), then
# extracted into the compiler's data directory and marked there as extracted,
# so the compiler finds them and fetches nothing. Fetched here rather than by
# the compiler: it runs with os.name=Mac OS X, and a JDK before 21 then looks
# for jdk.net.MacOSXSocketOptions on its first connection and fails
# (ClassNotFoundException); JDK 21 and later pick the platform at build time.
# An archive with no pinned digest is not downloaded.
kmp_x64_deps() {
  local deps="$1/dependencies" props="$2" base dep sub url sums sum got
  shift 2
  if [ -n "${KMP_X64_SUMS:-}" ]; then
    sums="$(cat "$KMP_X64_SUMS")" || return 1
  else
    sums="$KMP_X64_PINNED"
  fi
  base="$(sed -n 's/^dependenciesUrl *= *//p' "$props")"
  for dep in "$@"; do
    grep -qx "$dep" "$deps/.extracted" 2>/dev/null && [ -d "$deps/$dep" ] && continue
    sum="$(awk -v f="$dep.tar.gz" '{ sub(/^\*/, "", $2) } $2 == f { print $1 }' <<<"$sums")"
    if [ -z "$sum" ]; then
      err "no pinned checksum for $dep.tar.gz: set KMP_X64_SUMS to a SHA256SUMS file you trust"
      return 1
    fi
    sub="$(awk -F' *= *' -v k="$dep.default" '$1 == k { sub(/^remote:public:/, "", $2); print $2 }' "$props")"
    url="$base/${sub:+$sub/}$dep.tar.gz"
    log "$dep, from $url (once)"
    if ! curl -fL --progress-bar -o "$deps/$dep.tar.gz" "$url" >&2; then
      rm -f "$deps/$dep.tar.gz"
      err "download failed: $url"
      return 1
    fi
    got="$(sha256sum "$deps/$dep.tar.gz" | cut -d' ' -f1)"
    if [ "$got" != "$sum" ]; then
      rm -f "$deps/$dep.tar.gz"
      err "$dep.tar.gz does not match its pinned checksum: expected $sum, got $got ($url)"
      return 1
    fi
    rm -rf "${deps:?}/$dep" || return 1
    if ! tar -xzf "$deps/$dep.tar.gz" -C "$deps" || [ ! -d "$deps/$dep" ]; then
      rm -rf "${deps:?}/$dep" "$deps/$dep.tar.gz"
      err "$dep.tar.gz could not be extracted"
      return 1
    fi
    rm -f "$deps/$dep.tar.gz"
    echo "$dep" >>"$deps/.extracted" || return 1
  done
}

# A copy of the Linux distribution with the iOS runtimes of the macOS one.
# Built in a scratch directory and moved into the cache only once the
# download, the copy and the extraction succeeded and all iOS runtimes are
# there; a cached copy counts only with the mark written then and the
# requested target runtime present (older caches may lack ios_x64).
kmp_distribution() {
  local version="$1" needed="${2:-}" linux dist archive partial target url
  dist="$KMP_CACHE/kotlin-native-$version"
  if [ "$KMP_HOST" = aarch64 ]; then
    linux="$(kmp_arm64_home)" || return 1
  else
    linux="$HOME/.konan/kotlin-native-prebuilt-linux-x86_64-$version"
  fi
  if [ ! -d "$linux" ]; then
    err "Kotlin/Native $version is not in ~/.konan: Gradle downloads it on its first iOS build"
    return 1
  fi
  if [ -f "$dist/.omarchy-kmp-complete" ]; then
    if [ -n "$needed" ]; then
      if [ -n "$(ls -A "$dist/konan/targets/$needed" 2>/dev/null)" ]; then
        echo "$dist"
        return 0
      fi
    elif [ -n "$(ls -A "$dist/konan/targets/ios_arm64" 2>/dev/null)" ] &&
      [ -n "$(ls -A "$dist/konan/targets/ios_simulator_arm64" 2>/dev/null)" ] &&
      [ -n "$(ls -A "$dist/konan/targets/ios_x64" 2>/dev/null)" ]; then
      echo "$dist"
      return 0
    fi
  fi
  mkdir -p "$KMP_CACHE" || return 1
  local lock="$KMP_CACHE/.kotlin-native-$version.lock"
  (
    flock 9 || exit 1
    if [ -f "$dist/.omarchy-kmp-complete" ]; then
      if [ -n "$needed" ]; then
        if [ -n "$(ls -A "$dist/konan/targets/$needed" 2>/dev/null)" ]; then
          exit 0
        fi
      elif [ -n "$(ls -A "$dist/konan/targets/ios_arm64" 2>/dev/null)" ] &&
        [ -n "$(ls -A "$dist/konan/targets/ios_simulator_arm64" 2>/dev/null)" ] &&
        [ -n "$(ls -A "$dist/konan/targets/ios_x64" 2>/dev/null)" ]; then
        exit 0
      fi
    fi
    log "Kotlin/Native $version: the iOS runtime of its macOS distribution, from Maven Central (about 300 MB, once)" >&2
    archive="$KMP_CACHE/kotlin-native-macos-$version.$$.tar.gz"
    partial="$KMP_CACHE/.kotlin-native-$version.$$.partial"
    url="${KMP_MAVEN:-https://repo.maven.apache.org/maven2}/org/jetbrains/kotlin/kotlin-native-prebuilt/$version/kotlin-native-prebuilt-$version-macos-x86_64.tar.gz"
    rm -rf "$partial" "$archive" || exit 1
    if ! curl -fL --progress-bar -o "$archive" "$url"; then
      rm -f "$archive"
      err "download failed: $url"
      exit 1
    fi
    if [ -f "$dist/.omarchy-kmp-complete" ]; then
      # Existing distribution is already usable by concurrent arm64 links:
      # stage only the missing target directories and move them in atomically.
      mkdir -p "$partial" "$dist/konan/targets" || { rm -rf "$partial" "$archive"; exit 1; }
      if ! tar -xzf "$archive" --strip-components=1 -C "$partial" \
        "kotlin-native-prebuilt-macos-x86_64-$version/konan/targets/ios_arm64" \
        "kotlin-native-prebuilt-macos-x86_64-$version/konan/targets/ios_simulator_arm64" \
        "kotlin-native-prebuilt-macos-x86_64-$version/konan/targets/ios_x64"; then
        rm -rf "$partial" "$archive"
        err "the macOS distribution of Kotlin/Native $version could not be extracted (archive kept out of the cache)"
        exit 1
      fi
      rm -f "$archive"
      for target in ios_arm64 ios_simulator_arm64 ios_x64; do
        if [ -z "$(ls -A "$partial/konan/targets/$target" 2>/dev/null)" ]; then
          rm -rf "$partial"
          err "the macOS distribution of Kotlin/Native $version has no $target runtime"
          exit 1
        fi
        if [ -z "$(ls -A "$dist/konan/targets/$target" 2>/dev/null)" ]; then
          rm -rf "$dist/konan/targets/$target"
          mv "$partial/konan/targets/$target" "$dist/konan/targets/$target" || { rm -rf "$partial"; exit 1; }
        fi
      done
      rm -rf "$partial"
      exit 0
    fi
    if ! cp -al "$linux" "$partial"; then
      rm -rf "$partial" "$archive"
      err "could not copy $linux into $KMP_CACHE"
      exit 1
    fi
    if ! tar -xzf "$archive" --strip-components=1 -C "$partial" \
      "kotlin-native-prebuilt-macos-x86_64-$version/konan/targets/ios_arm64" \
      "kotlin-native-prebuilt-macos-x86_64-$version/konan/targets/ios_simulator_arm64" \
      "kotlin-native-prebuilt-macos-x86_64-$version/konan/targets/ios_x64"; then
      rm -rf "$partial" "$archive"
      err "the macOS distribution of Kotlin/Native $version could not be extracted (archive kept out of the cache)"
      exit 1
    fi
    rm -f "$archive"
    for target in ios_arm64 ios_simulator_arm64 ios_x64; do
      if [ -z "$(ls -A "$partial/konan/targets/$target" 2>/dev/null)" ]; then
        rm -rf "$partial"
        err "the macOS distribution of Kotlin/Native $version has no $target runtime"
        exit 1
      fi
    done
    touch "$partial/.omarchy-kmp-complete" || { rm -rf "$partial"; exit 1; }
    rm -rf "$dist" && mv "$partial" "$dist" || { rm -rf "$partial"; exit 1; }
  ) 9>"$lock" || return 1
  echo "$dist"
}

# The data directory of the compiler: the Apple parts declared extracted.
kmp_data() {
  local sdk="$1" bundle="$2" data toolchain dep
  toolchain="$KMP_CACHE/toolchain"
  mkdir -p "$toolchain/usr/bin" || return 1
  printf '#!/bin/sh\n# lld in its Mach-O mode (ld64): it picks the mode from the name it is called by\nexec %s "$@"\n' \
    "$bundle/toolset/bin/ld64.lld" >"$toolchain/usr/bin/ld" || return 1
  chmod +x "$toolchain/usr/bin/ld" || return 1
  # A static framework is archived by libtool: llvm-libtool-darwin, the llvm-lib of the toolset
  printf '#!/bin/sh\n# libtool of Xcode: llvm-libtool-darwin of the SDK toolset\nexec %s "$@"\n' \
    "$bundle/toolset/bin/llvm-lib" >"$toolchain/usr/bin/libtool" || return 1
  chmod +x "$toolchain/usr/bin/libtool" || return 1
  ln -sfn "$bundle/Developer/Toolchains/XcodeDefault.xctoolchain/usr/lib" "$toolchain/usr/lib" || return 1
  data="$KMP_CACHE/data"
  mkdir -p "$data/dependencies" || return 1
  ln -sfn "$toolchain" "$data/dependencies/omarchy-kmp-toolchain" || return 1
  ln -sfn "$sdk" "$data/dependencies/omarchy-kmp-sdk" || return 1
  touch "$data/dependencies/.extracted" || return 1
  for dep in omarchy-kmp-toolchain omarchy-kmp-sdk; do
    grep -qx "$dep" "$data/dependencies/.extracted" || echo "$dep" >>"$data/dependencies/.extracted" || return 1
  done
  echo "$data"
}

# Links one framework. $1: the dump of omarchyKmpFrameworks for one project.
kmp_link() {
  local block="$1" target="$2" out="$3" dynamic="$4" version path build name static dist data sdk bundle props llvm ffi host=linux_x64
  version="$(awk -F'\t' '$1 == "VERSION" { print $2 }' <<<"$block")"
  if [ "$KMP_HOST" = aarch64 ]; then
    [ "$version" = "$KMP_ARM64_VERSION" ] ||
      log "the project's Kotlin plugin is $version; Kotlin/Native $KMP_ARM64_VERSION (the aarch64 build) compiles and links"
    version="$KMP_ARM64_VERSION" host=linux_arm64
  fi
  IFS=$'\t' read -r _ path build name static < <(grep $'^FRAMEWORK\t' <<<"$block") || {
    err "no FRAMEWORK line in the Gradle dump"
    return 1
  }
  out="${out:-$build/omarchy-kmp/$target}"
  bundle="$SDKS/darwin.artifactbundle"
  sdk="$(find "$bundle/Developer/Platforms/$(kmp_platform "$target").platform/Developer/SDKs" \
    -maxdepth 1 -name "$(kmp_platform "$target")[0-9]*.sdk" 2>/dev/null | sort -V | tail -n 1)"
  if [ -z "$sdk" ]; then
    err "no $(kmp_platform "$target") SDK in $bundle: install-toolchain.sh first"
    return 1
  fi
  dist="$(kmp_distribution "$version" "$target")" || return 1
  data="$(kmp_data "$sdk" "$bundle")" || { err "could not set up the compiler data in $KMP_CACHE"; return 1; }
  props="$dist/konan/konan.properties"
  llvm="$(sed -n "s/^llvm\.$host\.user *= *//p" "$props")"
  ffi="$(sed -n "s/^libffiDir\.$host *= *//p" "$props")"
  if [ "$KMP_HOST" = aarch64 ]; then
    kmp_arm64_deps "$data" "$llvm" "$ffi" || return 1
  else
    kmp_x64_deps "$data" "$props" "$llvm" "$ffi" || return 1
  fi
  local overrides="llvmHome.macos_x64=$llvm;libffiDir.macos_x64=$ffi;dependencies.macos_x64=$llvm $ffi"
  overrides+=";dependencies.macos_x64-$target=;targetToolchain.macos_x64-$target=omarchy-kmp-toolchain"
  overrides+=";additionalToolsDir.macos_x64=omarchy-kmp-toolchain;targetSysRoot.$target=omarchy-kmp-sdk"

  # An exported library is a library too: given once, whichever line names it first
  local args=() line kind value
  local -A given=()
  while IFS=$'\t' read -r kind value; do
    # The compiler adds its own platform klibs; Gradle's copies (listed on aarch64) would clash with them
    [ "$kind" = LIBRARY ] && [[ "$value" == */klib/platform/* ]] && continue
    # A JVM jar some Kotlin/Native artifacts declare (apollo-annotations 3.x: org.jetbrains:annotations):
    # the Gradle plugin keeps it off the compiler's command line, and the compiler fails the link on it
    [ "$kind" = LIBRARY ] && [[ "$value" == *.jar ]] && continue
    case "$kind" in
    INCLUDE | LIBRARY | EXPORT)
      [ -n "${given[$value]:-}" ] || args+=(-library "$value")
      given[$value]=1
      ;;
    esac
    case "$kind" in
    INCLUDE) args+=("-Xinclude=$value") ;;
    EXPORT) args+=("-Xexport-library=$value") ;;
    ARG) args+=("$value") ;;
    LINKER) args+=(-linker-option "$value") ;;
    BINOPT) args+=("-Xbinary=$value") ;;
    esac
  done <<<"$block"
  [ "$static" = true ] && [ "$dynamic" != true ] && args+=(-Xstatic-framework)

  log "$path: $name.framework for $target (Kotlin/Native $version, $(basename "$sdk"), several minutes)"
  mkdir -p "$out" || return 1
  rm -rf "${out:?}/$name.framework" || return 1
  if ! KONAN_USE_INTERNAL_SERVER=1 "$dist/bin/kotlinc-native" "-Dos.name=Mac OS X" -Dos.arch=x86_64 \
    "-Xoverride-konan-properties=$overrides" "-Xkonan-data-dir=$data" -opt -Xadd-light-debug=disable \
    -produce framework -target "$target" -module-name "$name" -o "$out/$name" "${args[@]}" >"$out/kotlinc.log" 2>&1; then
    grep -v '^[[:space:]]*at ' "$out/kotlinc.log" | grep -iE 'error|exception' | head -n 20 >&2
    err "the link failed, the whole output is in $out/kotlinc.log"
    return 1
  fi
  line="$(awk -F'\t' '$1 == "RESOURCES" { print $2 }' <<<"$block")"
  if [ -n "$line" ]; then
    rm -rf "$out/compose-resources" || return 1
    if [ ! -d "$line" ] || ! cp -r "$line" "$out/compose-resources"; then
      rm -rf "$out/compose-resources"
      err "could not copy the Compose resources from $line"
      return 1
    fi
    log "Compose resources: $out/compose-resources, to copy into the .app as compose-resources/"
  fi
  log "framework: $out/$name.framework"
  [ "$XCFRAMEWORK" != true ] || kmp_xcframework "$out/$name.framework" "$target"
}

kmp_main() {
  local dir="." module="" target="ios_arm64" out="" dynamic=false gradle_target task dump block
  while [ "$#" -gt 0 ]; do
    case "$1" in
    --module) module="${2:?--module needs a project path, like :shared}"; shift 2 ;;
    --target) target="${2:?--target needs ios_arm64, ios_simulator_arm64 or ios_x64}"; shift 2 ;;
    --out) out="${2:?--out needs a directory}"; shift 2 ;;
    --dynamic) dynamic=true; shift ;;
    --xcframework) XCFRAMEWORK=true; shift ;;
    -h | --help) kmp_usage; return 0 ;;
    -*) err "unknown option $1"; kmp_usage >&2; return 2 ;;
    *) dir="$1"; shift ;;
    esac
  done
  gradle_target="$(kmp_gradle_target "$target")" || {
    err "unknown target $target: ios_arm64, ios_simulator_arm64 or ios_x64"
    return 2
  }
  [ -x "$dir/gradlew" ] || { err "$dir has no gradlew: give the root of a Gradle build"; return 1; }
  local gradle_args=()
  case "$KMP_HOST" in
  x86_64) ;;
  aarch64)
    local home
    home="$(kmp_arm64_home)" || return 1
    gradle_args+=(--no-daemon -PomarchyKmpHostArch=amd64 "-Pkotlin.native.home=$home")
    ;;
  *) err "linux x86_64 or aarch64 only"; return 1 ;;
  esac
  if ! command -v java >/dev/null 2>&1; then
    err "Gradle needs a JDK on the PATH (java)"
    return 1
  fi
  dir="$(cd "$dir" && pwd)"
  task="${module:+$module:}omarchyKmpFrameworks"
  log "Gradle: the klibs of the iOS framework and what it exports ($gradle_target)"
  dump="$(cd "$dir" && ./gradlew -q --console=plain "${gradle_args[@]}" -I "$KMP_INIT" "-PomarchyKmpTarget=$gradle_target" "$task")" || {
    err "Gradle failed, see above"
    return 1
  }
  if ! grep -q $'^FRAMEWORK\t' <<<"$dump"; then
    err "no framework declared for $gradle_target${module:+ in $module} (kotlin { $gradle_target { binaries.framework { } } })"
    return 1
  fi
  # One file a framework, from its VERSION line to the next one
  local blocks status=0
  blocks="$(mktemp -d)"
  awk -v dir="$blocks" '/^VERSION\t/ { n++ } n { print > (dir "/" n) }' <<<"$dump"
  for block in "$blocks"/*; do
    kmp_link "$(cat "$block")" "$target" "$out" "$dynamic" || { status=1; break; }
  done
  rm -rf "$blocks"
  return "$status"
}

# <Name>.framework wrapped as <Name>.xcframework next to it, the layout a
# SwiftPM .binaryTarget(path:) takes, with the slice of its target: ios-arm64
# for a device, ios-arm64-simulator or ios-x86_64-simulator (platform variant
# simulator) for the simulator.
kmp_xcframework() {
  local framework="$1" target="${2:-ios_arm64}" name xc id arch variant
  case "$target" in
  ios_arm64) id=ios-arm64 arch=arm64 variant="" ;;
  ios_simulator_arm64) id=ios-arm64-simulator arch=arm64 variant=simulator ;;
  ios_x64) id=ios-x86_64-simulator arch=x86_64 variant=simulator ;;
  *) err "no xcframework slice for $target"; return 1 ;;
  esac
  name=$(basename "$framework" .framework)
  xc="$(dirname "$framework")/$name.xcframework"
  [ -d "$framework" ] || { err "no $framework to wrap"; return 1; }
  rm -rf "$xc" || return 1
  if ! { mkdir -p "$xc/$id" && cp -a "$framework" "$xc/$id/" &&
    python3 - "$xc/Info.plist" "$name" "$id" "$arch" "$variant" <<'PY'
import plistlib, sys

path, name, ident, arch, variant = sys.argv[1:]
library = {
    "LibraryIdentifier": ident,
    "LibraryPath": f"{name}.framework",
    "BinaryPath": f"{name}.framework/{name}",
    "SupportedArchitectures": [arch],
    "SupportedPlatform": "ios",
}
if variant:
    library["SupportedPlatformVariant"] = variant
with open(path, "wb") as f:
    plistlib.dump({
        "AvailableLibraries": [library],
        "CFBundlePackageType": "XFWK",
        "XCFrameworkFormatVersion": "1.0",
    }, f)
PY
  }; then
    rm -rf "$xc"
    err "could not write $xc"
    return 1
  fi
  log "xcframework: $xc"
}

# Sourced (tests/kmp-framework/run.sh), only the functions are defined.
[ "${BASH_SOURCE[0]}" = "$0" ] || return 0

case " $* " in
*" -h "* | *" --help "*) kmp_usage ;;
*) kmp_main "$@" ;;
esac
