"""The native parts that make the shared verify app (fixtures/verify-app) run on Android and iOS.

The fixture holds no build files (nor does its source of truth in the viewer's repository): this module copies the
app into a throwaway git repository and writes Gradle's files or ios/Package.swift there, with pinned versions, the
same "code writes the files" way as _android_runtime.py and _ios_simulators.py. L1's and L2's native tests use it.
A missing tool skips, or fails when CI or the platform's JSONUI_REQUIRE_* variable is set (_android_runtime._missing).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests import _android_runtime

HERE = Path(__file__).resolve().parent
APP = HERE / "fixtures" / "verify-app"

#: The pinned versions. run-suites.sh prints them on one line (as it does _android_runtime.PINNED).
GRADLE = "8.13"            # ~/.gradle/wrapper/dists/gradle-8.13-bin (else -all)/*/gradle-8.13/bin/gradle; 8.14
                           # stops AGP 8.13's unit-test coverage (jacocoCoverageOutputFile, 06 section 19.3)
AGP = "8.13.2"             # com.android.tools.build:gradle (from Gradle's cache; --offline)
KOTLIN = "2.2.20"          # org.jetbrains.kotlin.android
SWIFT_TOOLS = "6.2"        # ios/Package.swift's swift-tools-version (.defaultIsolation needs 6.2)
COMPILE_SDK = 36           # <Android SDK>/platforms/android-36
TEST_LIBS = _android_runtime.PINNED   # the jars the generated tests' runtime uses
#: The app's own code (ApiClient.kt) calls okhttp, okio and coroutines (implementation); the generated tests'
#: harness uses kotlin.reflect.full (kotlin-reflect of KOTLIN). 06 section 19.3.
MAIN_LIBS = [(a, v) for a, v in TEST_LIBS
             if a in ("com.squareup.okhttp3/okhttp", "com.squareup.okio/okio-jvm", "org.jetbrains.kotlinx/kotlinx-coroutines-core-jvm")]
REFLECT = ("org.jetbrains.kotlin/kotlin-reflect", KOTLIN)
#: The generated tests run under RobolectricTestRunner, on Android 35 (not compileSdk). android-all is resolved by
#: Gradle and handed to Robolectric offline (it never fetches, never writes ~/.m2). 06 section 19.3.
ROBOLECTRIC = "4.18.1"
ROBOLECTRIC_SDK = 35
ANDROID_ALL = "15-robolectric-14663667-2-i7"   # robolectric 4.18.1's DefaultSdkProvider entry for SDK 35
#: With this variable set (by a person, once, never by a test or run-suites.sh), gradlew goes without --offline and
#: fills Gradle's cache from google() and mavenCentral() (06 section 19.3, "filling the cache").
ONLINE = "JSONUI_VERIFY_NATIVE_ONLINE"

GRADLE_CACHE = Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1"
#: git without the user's configuration, hooks or signing, at a fixed date (00 section 7.1)
GIT_ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
           "GIT_AUTHOR_DATE": "2026-01-15T00:00:00+0000", "GIT_COMMITTER_DATE": "2026-01-15T00:00:00+0000"}
GIT_ARGS = ["-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
            "-c", "core.hooksPath=/dev/null", "-c", "init.defaultBranch=main"]
IGNORE = "build/\n.gradle/\n.kotlin/\nlocal.properties\n.swiftpm/\n.build/\n"


def _missing(why: str, require: str) -> None:
    if os.environ.get("CI") or os.environ.get(require):
        pytest.fail(why)
    pytest.skip(why)


def _git(cwd: Path, *args: str) -> None:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_ENV)
    subprocess.run(["git", *GIT_ARGS, *args], cwd=cwd, env=env, check=True, capture_output=True)


def copy_app(dst: Path) -> Path:
    """fixtures/verify-app copied to dst, made a git repository with one commit (no user settings, hooks or
    signing; a fixed date). Returns dst."""
    shutil.copytree(APP, dst)
    _git(dst, "init", "-q")
    _git(dst, "add", "-A")
    _git(dst, "commit", "-q", "-m", "verify-app")
    return dst


def commit_native(app: Path) -> None:
    """The build files android_project / ios_package wrote, in one more commit ("verify-app native build files"), so
    the copy's git status shows only what a run changes (.gitignore keeps local.properties and build outputs out)."""
    _git(app, "add", "-A")
    _git(app, "commit", "-q", "-m", "verify-app native build files")


def android_sdk() -> Path | None:
    for v in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")):
        if v and Path(v).is_dir():
            return Path(v)
    home = Path.home() / "Library" / "Android" / "sdk"
    return home if home.is_dir() else None


def gradle_dist() -> Path | None:
    dists = Path.home() / ".gradle" / "wrapper" / "dists"
    for kind in ("bin", "all"):
        found = [d for d in sorted((dists / f"gradle-{GRADLE}-{kind}").glob(f"*/gradle-{GRADLE}")) if (d / "bin" / "gradle").is_file()]
        if found:
            return found[0]
    return None


#: Resolves what the project's build and its tests take, and nothing else (no compile).
RESOLVE = """allprojects { p ->
    if (p.path != ':app') return
    p.tasks.register('jsonuiResolve') {
        doLast {
            ['debugCompileClasspath', 'debugRuntimeClasspath', 'debugUnitTestCompileClasspath',
             'debugUnitTestRuntimeClasspath', 'robolectricRuntime'].each { name ->
                p.configurations.getByName(name).incoming.artifactView {
                    attributes { attribute(Attribute.of('artifactType', String), 'jar') }
                }.files.files
            }
        }
    }
}
"""


def _gap_in(out: str) -> str | None:
    """The first coordinate Gradle's output says it does not have offline."""
    m = (re.search(r"could not resolve plugin artifact '([^']+)'", out)
         or re.search(r"No cached version of (\S+) available for offline mode", out)
         or re.search(r"Could not download \S+ \((\S+)\)", out))
    return m.group(1) if m else None


def _offline_gap(android: Path) -> str | None:
    """What Gradle --offline lacks for this project, by asking Gradle; None when it resolves everything.

    Not by looking for the files: Gradle drops a .pom it has not read for a while and goes on from what it parsed of it,
    so a plugin whose marker has no file left still resolves (2027-01-02: AGP 8.13.2, and the whole test passed)."""
    init = android / ".gradle" / "jsonui-resolve.init.gradle"   # in .gitignore
    init.parent.mkdir(exist_ok=True)
    init.write_text(RESOLVE, encoding="utf-8")
    run = subprocess.run([str(android / "gradlew"), "--no-daemon", "--console=plain", "-I", str(init), ":app:jsonuiResolve"],
                         cwd=android, capture_output=True, text=True)
    if run.returncode == 0:
        return None
    out = run.stdout + run.stderr
    return _gap_in(out) or "something (Gradle: " + " ".join(out.partition("* What went wrong:")[2].split())[:400] + ")"


def _jdk_major(home: Path) -> str:
    try:
        for line in (home / "release").read_text(encoding="utf-8").splitlines():
            if line.startswith("JAVA_VERSION="):
                return line.split("=", 1)[1].strip().strip('"').split(".")[0]
    except OSError:
        pass
    return ""


def jdk17() -> Path | None:
    """A JDK 17 (Gradle 8.14 does not run on 25): JAVA_HOME when it is 17 (as run-suites.sh exports it), else
    Homebrew's openjdk@17, else what /usr/libexec/java_home -v 17 names."""
    found = subprocess.run(["/usr/libexec/java_home", "-v", "17"], capture_output=True, text=True).stdout.strip() \
        if Path("/usr/libexec/java_home").exists() else ""
    for v in (os.environ.get("JAVA_HOME"), "/opt/homebrew/opt/openjdk@17/libexec/openjdk.jdk/Contents/Home", found):
        if v and (Path(v) / "bin" / "java").is_file() and _jdk_major(Path(v)) == "17":
            return Path(v)
    return None


def android_project(app: Path) -> None:
    """Gradle's files in app/android (06 section 19.3). A missing Android SDK, Gradle distribution, JDK 17, AGP,
    Kotlin or TEST_LIBS jar skips or fails (JSONUI_REQUIRE_ANDROID_GRADLE). With JSONUI_VERIFY_NATIVE_ONLINE=1
    Gradle is not asked and gradlew goes without --offline (the one run that fills the cache)."""
    need = "JSONUI_REQUIRE_ANDROID_GRADLE"
    online = os.environ.get(ONLINE) == "1"
    sdk = android_sdk()
    if sdk is None or not (sdk / "platforms" / f"android-{COMPILE_SDK}").is_dir():
        _missing(f"no Android SDK with platforms/android-{COMPILE_SDK}", need)
    dist = gradle_dist()
    if dist is None:
        _missing(f"no Gradle {GRADLE} distribution under ~/.gradle/wrapper/dists", need)
    java = jdk17()
    if java is None:
        _missing("no JDK 17 (JAVA_HOME, or /opt/homebrew/opt/openjdk@17)", need)
    # taken while the app is built, which the question to Gradle below does not do
    if not online and not any((GRADLE_CACHE / "com.android.tools.build" / "aapt2").glob(f"{AGP}-*")):
        _missing(f"aapt2 {AGP} is not in the Gradle cache", need)
    a = app / "android"
    (a / "app").mkdir(parents=True, exist_ok=True)
    (a / "settings.gradle.kts").write_text(
        "pluginManagement { repositories { google(); mavenCentral() } }\n"
        "dependencyResolutionManagement { repositories { google(); mavenCentral() } }\n"
        'rootProject.name = "verify-app"\n'
        'include(":app")\n', encoding="utf-8")
    (a / "build.gradle.kts").write_text(
        "plugins {\n"
        f'    id("com.android.application") version "{AGP}" apply false\n'
        f'    id("org.jetbrains.kotlin.android") version "{KOTLIN}" apply false\n'
        "}\n", encoding="utf-8")
    libs = ("".join(f'    implementation("{ga.replace("/", ":")}:{v}")\n' for ga, v in MAIN_LIBS)
            + "".join(f'    testImplementation("{ga.replace("/", ":")}:{v}")\n' for ga, v in [*TEST_LIBS, REFLECT])
            + f'    testImplementation("org.robolectric:robolectric:{ROBOLECTRIC}")\n'
            + f'    robolectricRuntime("org.robolectric:android-all-instrumented:{ANDROID_ALL}")\n')
    (a / "app" / "build.gradle.kts").write_text(
        "plugins {\n"
        '    id("com.android.application")\n'
        '    id("org.jetbrains.kotlin.android")\n'
        "    jacoco\n"
        "}\n"
        "android {\n"
        '    namespace = "com.example.verifyapp"\n'
        f"    compileSdk = {COMPILE_SDK}\n"
        "    defaultConfig { minSdk = 24 }\n"
        "    buildTypes { debug { enableUnitTestCoverage = true } }\n"
        # Java's target must match Kotlin's (17, the JDK the legs run on), or compileDebugKotlin stops
        "    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }\n"
        "}\n"
        "val robolectricRuntime by configurations.creating\n"
        "val robolectricDeps by tasks.registering(Copy::class) {\n"
        "    from(robolectricRuntime)\n"
        '    into(layout.buildDirectory.dir("robolectric-deps"))\n'
        "}\n"
        "tasks.withType<Test> {\n"
        '    dependsOn("robolectricDeps")\n'
        '    systemProperty("robolectric.offline", "true")\n'
        '    systemProperty("robolectric.dependency.dir", layout.buildDirectory.dir("robolectric-deps").get().asFile.absolutePath)\n'
        "    configure<JacocoTaskExtension> {\n"
        "        isIncludeNoLocationClasses = true\n"
        '        excludes = listOf("jdk.internal.*")\n'
        "    }\n"
        "}\n"
        "dependencies {\n" + libs + "}\n", encoding="utf-8")
    # an application module needs a main manifest; the fixture has none (the namespace comes from Gradle)
    manifest = a / "app" / "src" / "main" / "AndroidManifest.xml"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text('<?xml version="1.0" encoding="utf-8"?>\n'
                        '<manifest xmlns:android="http://schemas.android.com/apk/res/android" />\n', encoding="utf-8")
    props = a / "app" / "src" / "test" / "resources" / "robolectric.properties"
    props.parent.mkdir(parents=True, exist_ok=True)
    props.write_text(f"sdk={ROBOLECTRIC_SDK}\n", encoding="utf-8")
    (a / "gradle.properties").write_text("android.useAndroidX=true\norg.gradle.jvmargs=-Xmx2g\n", encoding="utf-8")
    (a / "local.properties").write_text(f"sdk.dir={sdk}\n", encoding="utf-8")
    gradlew = a / "gradlew"
    offline = "" if online else " --offline"
    gradlew.write_text(f'#!/bin/sh\nexport JAVA_HOME="{java}"\nexec "{dist}/bin/gradle"{offline} "$@"\n', encoding="utf-8")
    gradlew.chmod(0o755)
    (a / ".gitignore").write_text(IGNORE, encoding="utf-8")
    gap = None if online else _offline_gap(a)
    if gap:
        _missing(f"the Gradle cache lacks {gap} — run test_verify_run_executes_android.py once with {ONLINE}=1", need)


def ios_package(app: Path) -> None:
    """ios/Package.swift (06 section 19.3). No xcrun skips or fails (JSONUI_REQUIRE_IOS_SIMULATORS)."""
    if shutil.which("xcrun") is None:
        _missing("no xcrun", "JSONUI_REQUIRE_IOS_SIMULATORS")
    i = app / "ios"
    i.mkdir(parents=True, exist_ok=True)
    (i / "Package.swift").write_text(
        f"// swift-tools-version:{SWIFT_TOOLS}\n"
        "import PackageDescription\n"
        "\n"
        "let package = Package(\n"
        '    name: "VerifyApp",\n'
        "    platforms: [.iOS(.v17)],\n"
        '    products: [.library(name: "VerifyApp", targets: ["VerifyApp"])],\n'
        "    targets: [\n"
        '        .target(name: "VerifyApp", path: "Sources/VerifyApp", swiftSettings: [.defaultIsolation(MainActor.self)]),\n'
        '        .testTarget(name: "VerifyAppTests", dependencies: ["VerifyApp"], path: "Tests", sources: ["Generated", "Unit"],\n'
        "                    swiftSettings: [.defaultIsolation(MainActor.self)]),\n"
        "    ]\n"
        ")\n", encoding="utf-8")
    (i / ".gitignore").write_text(IGNORE, encoding="utf-8")
