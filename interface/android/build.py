"""Builds the Android app, without the Android SDK nor NDK.

    python build.py            # out/moawee.apk
    python build.py --library  # the Rust library only

Needs Rust with its Android library (rustup target add aarch64-linux-android), Python's « ziglang » package
(the C compiler), a JDK, and four files that tools.json names (see README.md). Nothing is downloaded.
"""

import argparse
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
OUT = HERE / "out"
MINE = pathlib.Path.home() / ".moawee"  # never in the repository: the signing key, the panel's authority
TARGET = "aarch64-linux-android"
API = 26  # Android 8: adaptive icons
# What the library may take from Android itself. The linker refuses anything else, as it would with the NDK:
# a name goes in this list only once Android is known to have it since API 26, or to be asked for as optional.
SYSTEM = {
    "c": """__errno abort bind calloc clock_gettime close connect dl_iterate_phdr epoll_create1 epoll_ctl epoll_wait
        eventfd fcntl fflush fprintf free freeaddrinfo fstat fwrite gai_strerror getaddrinfo getauxval getcwd getenv
        getpeername getsockname getsockopt lseek64 malloc memcmp memcpy memmove memset mmap munmap open poll
        posix_memalign prctl pthread_attr_destroy pthread_attr_init pthread_attr_setstacksize pthread_create
        pthread_detach pthread_getspecific pthread_join pthread_key_create pthread_key_delete pthread_mutex_lock
        pthread_mutex_unlock pthread_rwlock_rdlock pthread_rwlock_unlock pthread_rwlock_wrlock pthread_setspecific
        read readlink realloc realpath recv sched_getaffinity send setsockopt shutdown snprintf socket stat stderr
        strerror_r strlen syscall sysconf write writev""",
    "m": "pow",
    "dl": "dladdr dlsym",
    "log": "",
}
ZIG = [sys.executable, "-m", "ziglang"]
# Android's C library follows the same rules for calls and types as musl, whose headers zig has.
MUSL = ["-target", "aarch64-linux-musl", "-fPIC", "-O2", "-DNDEBUG", "-fno-sanitize=all",
        "-D__errno_location=__errno"]  # the one name that differs


def run(*command, **options):
    print("$", " ".join(str(part) for part in command)[:200], flush=True)
    return subprocess.run([str(part) for part in command], check=True, **options)


def wrapper(name, arguments):
    """A command that cargo can start in place of a C compiler or an archiver."""
    if os.name == "nt":
        path = OUT / f"{name}.bat"
        path.write_text(f'@"{sys.executable}" "{__file__}" --as {arguments} %*\r\n', encoding="utf-8")
    else:
        path = OUT / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{__file__}" --as {arguments} "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


def stand_in(tool, arguments):
    """« --as cc »: the compiler as cargo's crates call it for Android, given to zig for musl."""
    if tool == "cc":
        arguments = [one for one in arguments if not one.startswith("--target=")]
        return subprocess.call([*ZIG, "cc", *MUSL, *arguments])
    return subprocess.call([*ZIG, "ar", *arguments])


def libraries():
    """The folder the linker looks into: stand-ins for the system's, and the unwinder Rust asks for."""
    folder = OUT / "lib"
    folder.mkdir(exist_ok=True)
    for name, offered in SYSTEM.items():
        stub = OUT / f"lib{name}.s"
        stub.write_text(".text\n" + "".join(f".globl {one}\n{one}:\n" for one in offered.split()), encoding="utf-8")
        run(*ZIG, "cc", "-target", "aarch64-linux-musl", "-shared", "-nostdlib", f"-Wl,-soname,lib{name}.so", stub,
            "-o", folder / f"lib{name}.so")
    import ziglang
    source = pathlib.Path(ziglang.__file__).parent / "lib" / "libunwind"
    objects = []
    for name in ("libunwind.cpp", "UnwindLevel1.c", "UnwindLevel1-gcc-ext.c", "UnwindRegistersRestore.S",
                 "UnwindRegistersSave.S"):
        built = OUT / (name + ".o")
        flags = ["-std=c++17", "-fno-exceptions", "-fno-rtti", "-nostdinc++"] if name.endswith(".cpp") else []
        run(*ZIG, "c++" if name.endswith(".cpp") else "cc", *MUSL, *flags, "-funwind-tables", "-D_LIBUNWIND_IS_NATIVE_ONLY",
            "-D_LIBUNWIND_HIDE_SYMBOLS", "-fvisibility=hidden", "-I", source / "include", "-I", source / "src",
            "-c", source / "src" / name, "-o", built)
        objects.append(built)
    archive = folder / "libunwind.a"
    archive.unlink(missing_ok=True)
    run(*ZIG, "ar", "rcs", archive, *objects)
    return folder


def library():
    folder = libraries()
    settings = dict(os.environ)
    settings["CC_aarch64_linux_android"] = str(wrapper("cc", "cc"))
    settings["AR_aarch64_linux_android"] = str(wrapper("ar", "ar"))
    settings["CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER"] = "rust-lld"
    settings["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join([
        "-Clinker-flavor=ld.lld", f"-Lnative={folder}", "-Clink-arg=-zmax-page-size=16384",
        "-Clink-arg=--no-undefined"])
    run("cargo", "build", "--release", "--lib", "--target", TARGET, cwd=HERE, env=settings)
    return HERE / "target" / TARGET / "release" / "libmoawee.so"


def key():
    """The signing key, made once. Android updates an app only with the key that signed it: keep a copy."""
    folder = MINE / "android"
    store, password = folder / "key.p12", folder / "password"
    if not store.exists():
        folder.mkdir(parents=True, exist_ok=True)
        password.write_text(secrets.token_urlsafe(24), encoding="ascii")
        password.chmod(0o600)
        run("keytool", "-genkeypair", "-alias", "moawee", "-storetype", "PKCS12", "-keystore", store,
            "-storepass:file", password, "-keyalg", "RSA", "-keysize", "3072", "-validity", "10000", "-dname", "CN=MoaWee")
    return store, password


def package(built):
    tools = {name: str(pathlib.Path(path).expanduser())
             for name, path in json.loads((HERE / "tools.json").read_text(encoding="utf-8")).items()}
    for name in ("stubs", "classes", "dex"):
        shutil.rmtree(OUT / name, ignore_errors=True)
        (OUT / name).mkdir()
    javac = ("javac", "-Xlint:-options", "--release", "11", "-encoding", "utf-8")
    run(*javac, "-d", OUT / "stubs", *(HERE / "stubs").rglob("*.java"))
    run(*javac, "-cp", OUT / "stubs", "-d", OUT / "classes", *(HERE / "java").rglob("*.java"))
    run("java", "-cp", tools["r8"], "com.android.tools.r8.D8", "--release", "--min-api", API, "--classpath", OUT / "stubs",
        "--output", OUT / "dex", *(OUT / "classes").rglob("*.class"))
    run(tools["aapt2"], "compile", "--dir", HERE / "res", "-o", OUT / "res.zip")
    run(tools["aapt2"], "link", "-o", OUT / "base.apk", "-I", tools["framework"], "--manifest", HERE / "AndroidManifest.xml",
        OUT / "res.zip")
    with zipfile.ZipFile(OUT / "base.apk", "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(OUT / "dex" / "classes.dex", "classes.dex")
        apk.write(built, "lib/arm64-v8a/libmoawee.so")
        shared = [HERE.parents[1] / "panneau" / name for name in ("machines.css", "machines.js")]  # as in tauri.conf.json
        for file in sorted((HERE.parent / "ui").iterdir()) + shared:
            apk.write(file, f"assets/ui/{file.name}")
        authority = MINE / "ca" / "ca.crt"  # the certificate, public; its key stays where it is
        if authority.exists():
            apk.write(authority, "assets/ca.crt")
    store, password = key()
    run("java", "-cp", tools["apksig"], HERE / "Sign.java", store, password, OUT / "base.apk", OUT / "moawee.apk")
    return OUT / "moawee.apk"


def main():
    if sys.argv[1:2] == ["--as"]:
        return stand_in(sys.argv[2], sys.argv[3:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--library", action="store_true", help="the Rust library only")
    asked = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    built = library()
    if not asked.library:
        built = package(built)
    print(built, built.stat().st_size)


if __name__ == "__main__":
    sys.exit(main())
