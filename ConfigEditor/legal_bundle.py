"""Create third-party notices, source information, and an SPDX inventory."""

from datetime import datetime, timezone
from hashlib import sha256
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from urllib.request import urlopen

from build_standalone import APP, ROOT


MANIFEST = ROOT / "legal" / "third-party.json"
WINDOWS_SYSTEM_DLL = re.compile(r"^(?:api-ms-win-(?:core|crt)-.*|ucrtbase\.dll)$", re.I)
WINDOWS_MSVCRT = {"vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll",
                  "vcruntime140_threads.dll", "msvcp140_1.dll", "msvcp140_2.dll",
                  "msvcp140_atomic_wait.dll", "msvcp140_codecvt_ids.dll", "concrt140.dll"}
_LINUX_LIBRARY_INDEX = None


def _run(*command):
    return subprocess.check_output(command, text=True, stderr=subprocess.DEVNULL).strip()


def _revision():
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    try:
        return _run("git", "-C", str(ROOT.parent), "rev-parse", "HEAD")
    except (OSError, subprocess.CalledProcessError):
        return "unknown-local-revision"


def _python_license():
    candidates = [
        Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE",
        Path(sys.base_prefix) / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "LICENSE.txt",
        Path(sys.base_prefix) / "Lib" / "LICENSE.txt",
    ]
    candidates.extend(Path(sys.base_prefix).glob("pkgs/python-*/info/licenses/LICENSE"))
    candidates.extend(Path(sys.base_prefix).glob("pkgs/python-*/lib/python*/LICENSE.txt"))
    for path in candidates:
        if path.is_file():
            content = path.read_text(encoding="utf-8", errors="replace")
            if "Python Software Foundation License" in content:
                return path
    return None


def _copy_distribution_license(distribution_name, destination, filename):
    try:
        distribution = importlib.metadata.distribution(distribution_name)
    except importlib.metadata.PackageNotFoundError as exc:
        raise RuntimeError(f"Required packaging distribution is missing: {distribution_name}") from exc
    candidates = [Path(distribution.locate_file(item)) for item in (distribution.files or [])
                  if "license" in str(item).lower() or "copying" in str(item).lower()]
    source = next((path for path in candidates if path.is_file()), None)
    if source is None:
        raise RuntimeError(f"Could not locate the license file for {distribution_name}.")
    shutil.copy2(source, destination / filename)
    return distribution.version


def _linux_package_for(path):
    global _LINUX_LIBRARY_INDEX
    soname = path.name
    if _LINUX_LIBRARY_INDEX is None:
        try:
            linker_cache = _run("ldconfig", "-p").splitlines()
        except (OSError, subprocess.CalledProcessError) as exc:
            raise RuntimeError(f"Cannot inspect the Linux linker cache for bundled library: {path}") from exc
        _LINUX_LIBRARY_INDEX = {}
        for line in linker_cache:
            match = re.match(r"\s*(\S+)\s+\([^)]*\)\s+=>\s+(\S+)", line)
            if match and Path(match.group(2)).is_file():
                _LINUX_LIBRARY_INDEX.setdefault(match.group(1), []).append(Path(match.group(2)))
    host_paths = _LINUX_LIBRARY_INDEX.get(soname, [])
    exact = next((candidate for candidate in host_paths
                  if sha256(candidate.read_bytes()).digest() == sha256(path.read_bytes()).digest()), None)
    if exact is None:
        raise RuntimeError(f"Cannot match bundled Linux library byte-for-byte to an installed linker-cache file: {path}")
    try:
        matches = _run("dpkg-query", "-S", str(exact.resolve())).splitlines()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"Cannot map bundled Linux library to its owning package: {exact}") from exc
    if not matches:
        raise RuntimeError(f"No Debian package owns bundled library: {exact}")
    owner = matches[0].split(": ", 1)[0]
    try:
        binary, version = _run("dpkg-query", "-W", "-f=${binary:Package}\t${Version}", owner).split("\t", 1)
        source, source_version = _run("dpkg-query", "-W", "-f=${source:Package}\t${source:Version}", owner).split("\t", 1)
        copyright_path = Path("/usr/share/doc") / binary.split(":", 1)[0] / "copyright"
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        raise RuntimeError(f"Cannot read package metadata for {owner} (from {path})") from exc
    if not copyright_path.is_file():
        raise RuntimeError(f"Missing copyright notice for Linux package {binary}: {copyright_path}")
    return {
        "name": binary, "version": version, "source": source,
        "sourceVersion": source_version, "copyrightPath": copyright_path,
        "url": f"https://launchpad.net/ubuntu/+source/{source}/{source_version}",
    }


def _find_msvc_redist(root):
    if not root:
        raise RuntimeError("Windows packaging requires --vc-redist-root pointing to official Visual Studio 2022 VC\\Redist\\MSVC files.")
    redist = Path(root).resolve()
    if not redist.exists() or "redist" not in str(redist).lower() or "msvc" not in str(redist).lower():
        raise RuntimeError("The VC redistributable root must be the official Visual Studio VC\\Redist\\MSVC directory.")
    candidates = list(redist.glob("**/x64/Microsoft.VC143.CRT/VCRUNTIME140.dll"))
    if not candidates:
        raise RuntimeError("No x64 Microsoft.VC143.CRT redistributable found under the supplied Visual Studio root.")
    return max(candidates, key=lambda path: path.stat().st_mtime).parent


def _classify_windows(bundle, vc_redist_root, authorized):
    crt_dir = _find_msvc_redist(vc_redist_root) if authorized else None
    classified = {}
    removed = []
    executable = bundle / f"{APP}.exe"
    if executable.is_file():
        classified[executable.relative_to(bundle).as_posix()] = {
            "id": "pyinstaller", "version": _package_version("PyInstaller")
        }
    for path in bundle.rglob("*.dll"):
        name = path.name.lower()
        if WINDOWS_SYSTEM_DLL.match(name):
            path.unlink()
            removed.append(path.name)
            continue
        if name in WINDOWS_MSVCRT:
            if not authorized:
                path.unlink()
                removed.append(path.name)
                continue
            source = crt_dir / path.name
            if not source.is_file():
                raise RuntimeError(f"Official VC redistributable is missing {path.name}; refusing to package the Python/PySide copy.")
            shutil.copy2(source, path)
            classified[path.relative_to(bundle).as_posix()] = {
                "id": "msvc-redist", "version": crt_dir.parent.parent.name,
                "sourceFile": source.as_posix(),
            }
        elif name.startswith("python3") or name.startswith("libpython"):
            classified[path.relative_to(bundle).as_posix()] = {"id": "python", "version": platform.python_version()}
        elif name.startswith(("libcrypto", "libssl")):
            classified[path.relative_to(bundle).as_posix()] = {"id": "openssl", "version": "3.x (verify exact bundled build)"}
        elif "shiboken6" in path.parts or "shiboken6" in name:
            classified[path.relative_to(bundle).as_posix()] = {"id": "pyside6", "version": _package_version("shiboken6")}
        elif name.startswith("qt6") or "plugins" in path.parts or "opengl32sw" in name:
            classified[path.relative_to(bundle).as_posix()] = {"id": "qt", "version": _package_version("PySide6-Essentials")}
        elif "pyside6" in path.parts:
            classified[path.relative_to(bundle).as_posix()] = {"id": "pyside6", "version": _package_version("PySide6-Essentials")}
        else:
            raise RuntimeError(f"Unclassified bundled Windows DLL: {path.relative_to(bundle)}")
    if authorized and not any(entry["id"] == "msvc-redist" for entry in classified.values()):
        raise RuntimeError("No official app-local Microsoft Visual C++ runtime DLLs were found and validated.")
    return classified, removed


def _package_version(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


def _native_files(bundle):
    suffixes = {".so", ".dylib", ".dll"}
    result = []
    for path in bundle.rglob("*"):
        if not path.is_file():
            continue
        name = path.name.lower()
        framework = next((part for part in reversed(path.parts) if part.lower().endswith(".framework")), None)
        framework_binary = bool(framework and name == framework[:-10].lower())
        if (path.suffix.lower() in suffixes or ".so." in name or framework_binary
                or name in {APP.lower(), f"{APP}.exe".lower()}):
            result.append(path)
    return result


def _classify_native(bundle, target, vc_redist_root=None, windows_redist_authorized=False):
    if target == "windows-x64":
        classified, removed = _classify_windows(bundle, vc_redist_root, windows_redist_authorized)
        return classified, {}, removed

    classified = {}
    linux_packages = {}
    for path in _native_files(bundle):
        relative = path.relative_to(bundle).as_posix()
        parts = {part.lower() for part in path.parts}
        name = path.name.lower()
        if name in {APP.lower(), f"{APP}.exe".lower()}:
            classified[relative] = {"id": "pyinstaller", "version": _package_version("PyInstaller")}
        elif name.startswith("libpython"):
            classified[relative] = {"id": "python", "version": platform.python_version()}
        elif "shiboken" in name or "pyside" in name:
            classified[relative] = {"id": "pyside6", "version": _package_version("PySide6-Essentials")}
        elif name.startswith("libicu"):
            classified[relative] = {"id": "icu", "version": "73.x (from bundled SONAME)"}
        elif name.startswith("libqt6"):
            classified[relative] = {"id": "qt", "version": _package_version("PySide6-Essentials")}
        elif target == "linux-x64" and path.parent == bundle / "_internal" and name.startswith("lib") and ".so" in name:
            package = _linux_package_for(path)
            key = package["name"]
            linux_packages[key] = package
            classified[relative] = {"id": f"linux:{key}", "version": package["version"]}
        elif "pyside6" in parts and "qt" in parts:
            classified[relative] = {"id": "qt", "version": _package_version("PySide6-Essentials")}
        elif "pyside6" in parts:
            classified[relative] = {"id": "pyside6", "version": _package_version("PySide6-Essentials")}
        elif "shiboken6" in parts or "shiboken6" in name:
            classified[relative] = {"id": "pyside6", "version": _package_version("shiboken6")}
        elif name.startswith(("libpython", "python3")) or any(part.startswith("python") for part in parts) and ".so" in name:
            classified[relative] = {"id": "python", "version": platform.python_version()}
        elif name.startswith(("libcrypto", "libssl")):
            classified[relative] = {"id": "openssl", "version": "3.x (see package metadata)"}
        elif target.startswith("macos-") and ("python.framework" in "/".join(parts) or path.name == "Python"):
            classified[relative] = {"id": "python", "version": platform.python_version()}
        elif target.startswith("macos-") and "plugins" in parts:
            classified[relative] = {"id": "qt", "version": _package_version("PySide6-Essentials")}
        elif target.startswith("macos-") and (".framework" in "/".join(parts) or "qt" in name.lower()):
            classified[relative] = {"id": "qt", "version": _package_version("PySide6-Essentials")}
        elif target.startswith("macos-"):
            raise RuntimeError(f"Unclassified bundled macOS library: {relative}")
        else:
            raise RuntimeError(f"Unclassified bundled native library: {relative}")
    if target.startswith("macos-") and not classified:
        raise RuntimeError("No bundled macOS native libraries were inventoried; refusing to emit an empty platform SBOM.")
    return classified, linux_packages, []


def _component_records(native_records, linux_packages):
    manifest = {item["id"]: dict(item) for item in json.loads(MANIFEST.read_text(encoding="utf-8"))["components"]}
    required = {"editor", "python", "pyside6", "qt", "pyinstaller", "pyinstaller-hooks-contrib"}
    required.update(entry["id"] for entry in native_records.values())
    components = {key: manifest[key] for key in required if key in manifest}
    for package in linux_packages.values():
        key = f"linux:{package['name']}"
        components[key] = {
            "id": key, "name": f"Ubuntu/Debian binary package {package['name']}",
            "version": package["version"], "license": "See included Debian copyright file",
            "copyright": "See included Debian copyright file", "source": package["url"],
        }
    for entry in native_records.values():
        component = components.get(entry["id"])
        if component and entry.get("version") and "detected" in component.get("version", ""):
            component["version"] = entry["version"]
    return components


def _write_upstream_license(destination, url, header):
    candidates = [Path("/usr/share/common-licenses/Apache-2.0")]
    for candidate in candidates:
        if candidate.is_file() and header in candidate.read_text(encoding="utf-8", errors="replace"):
            shutil.copy2(candidate, destination)
            return
    try:
        with urlopen(url, timeout=30) as response:
            content = response.read()
    except Exception as exc:
        raise RuntimeError(f"Could not retrieve required license text from {url}") from exc
    if header.encode("utf-8") not in content:
        raise RuntimeError(f"The license text retrieved from {url} did not contain its expected identifier.")
    destination.write_bytes(content)


def _write_upstream_document(destination, url, marker):
    try:
        with urlopen(url, timeout=30) as response:
            content = response.read()
    except Exception as exc:
        raise RuntimeError(f"Could not retrieve required third-party license document from {url}") from exc
    if marker.encode("utf-8") not in content:
        raise RuntimeError(f"The third-party license document retrieved from {url} was not recognized.")
    destination.write_bytes(content)


def _spdx(bundle, target, components, native_records, revision):
    packages = []
    relationships = []
    for key, component in sorted(components.items()):
        spdx_id = "SPDXRef-Package-" + re.sub(r"[^A-Za-z0-9.-]", "-", key)
        packages.append({
            "name": component["name"], "SPDXID": spdx_id,
            "versionInfo": component["version"], "downloadLocation": component["source"],
            "filesAnalyzed": False, "licenseConcluded": "NOASSERTION",
            "licenseDeclared": "NOASSERTION" if key.startswith("linux:") or key == "msvc-redist" else component["license"].split(" ")[0],
            "copyrightText": component["copyright"],
            "licenseComments": component["license"] if key == "msvc-redist" else "License not independently concluded by this generator.",
            "primaryPackagePurpose": "APPLICATION" if key == "editor" else "LIBRARY",
        })
    files = []
    package_ids = {key: "SPDXRef-Package-" + re.sub(r"[^A-Za-z0-9.-]", "-", key) for key in components}
    for number, path in enumerate(sorted((p for p in bundle.rglob("*") if p.is_file()), key=lambda p: p.as_posix()), 1):
        relative = path.relative_to(bundle).as_posix()
        try:
            file_type = "BINARY" if path.suffix.lower() in {".so", ".dylib", ".dll", ".exe"} or ".so." in path.name.lower() else "SOURCE"
            record = {
                "fileName": f"./{relative}", "SPDXID": f"SPDXRef-File-{number}",
                "checksums": [{"algorithm": "SHA256", "checksumValue": sha256(path.read_bytes()).hexdigest()}],
                "licenseConcluded": "NOASSERTION", "licenseInfoInFiles": ["NOASSERTION"],
                "copyrightText": "NOASSERTION", "fileTypes": [file_type],
            }
        except OSError as exc:
            raise RuntimeError(f"Could not checksum package file {relative}") from exc
        files.append(record)
        owner = native_records.get(relative)
        if owner and owner["id"] in package_ids:
            relationships.append({"spdxElementId": package_ids[owner["id"]], "relationshipType": "CONTAINS",
                                  "relatedSpdxElement": record["SPDXID"]})
    return {
        "spdxVersion": "SPDX-2.3", "dataLicense": "CC0-1.0", "SPDXID": "SPDXRef-DOCUMENT",
        "name": f"{APP}-{target}", "documentNamespace": f"https://github.com/JaviMaciasG/PhD-TFM-TFG-LatexTemplate/spdx/{APP}/{target}/{revision}",
        "creationInfo": {"creators": ["Tool: ConfigEditor legal_bundle.py"],
                         "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "licenseListVersion": "3.27"},
        "packages": packages, "files": files,
        "relationships": [
            {"spdxElementId": "SPDXRef-DOCUMENT", "relationshipType": "DESCRIBES",
             "relatedSpdxElement": package_ids["editor"]},
            *relationships,
            *({"spdxElementId": package_ids["editor"], "relationshipType": "DEPENDS_ON",
               "relatedSpdxElement": package_ids[key]} for key in components if key != "editor"),
        ],
    }


def generate_legal_files(bundle, target, vc_redist_root=None, windows_redist_authorized=False):
    """Add legal documentation to a staged native bundle; unknown binaries fail closed."""
    bundle = Path(bundle)
    if not bundle.is_dir():
        raise FileNotFoundError(f"Package bundle not found: {bundle}")
    if target == "windows-x64" and not windows_redist_authorized:
        (bundle / "LEEME-YA.txt").write_text(
            "ANTES DE ABRIR EL EDITOR\n"
            "========================\n\n"
            "Este paquete no incluye las bibliotecas de ejecución de Microsoft Visual C++.\n"
            "Antes de iniciar el editor, instala el redistribuible oficial de Microsoft\n"
            "Visual C++ 2015–2022 para Windows x64:\n\n"
            "Descarga directa: https://aka.ms/vc14/vc_redist.x64.exe\n"
            "Información oficial: https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist\n\n"
            "Ejecuta el instalador descargado y sigue sus instrucciones. Si ya tienes\n"
            "instalada una versión compatible, no necesitas repetir la instalación.\n"
            "No descargues DLL sueltas de otras páginas.\n",
            encoding="utf-8",
        )
    else:
        (bundle / "LEEME-YA.txt").unlink(missing_ok=True)
    system_files = []
    native_records, linux_packages, removed_windows = _classify_native(
        bundle, target, vc_redist_root, windows_redist_authorized)
    licenses_dir = bundle / "LICENSES"
    licenses_dir.mkdir(exist_ok=True)
    shutil.copy2(ROOT.parent / "LICENSE", bundle / "LICENSE")
    python_license = _python_license()
    if not python_license:
        raise RuntimeError("Could not locate the Python runtime license text; refusing to emit an incomplete package.")
    shutil.copy2(python_license, licenses_dir / "Python-PSF-2.0.txt")
    native_ids = {record["id"] for record in native_records.values()}
    if "openssl" in native_ids:
        _write_upstream_license(licenses_dir / "Apache-2.0.txt",
                                "https://www.apache.org/licenses/LICENSE-2.0.txt", "Apache License")
    if "icu" in native_ids:
        _write_upstream_license(licenses_dir / "ICU-Unicode-3.0.txt",
                                "https://raw.githubusercontent.com/unicode-org/icu/main/LICENSE",
                                "SPDX-License-Identifier: Unicode-3.0")
    _write_upstream_document(licenses_dir / "Qt-for-Python-licenses.html",
                             "https://doc.qt.io/qtforpython-6/licenses.html",
                             "Licenses Used in Qt for Python")
    _write_upstream_document(licenses_dir / "Qt-6-third-party-licenses.html",
                             "https://doc.qt.io/qt-6/licenses-used-in-qt.html",
                             "Third-Party Code Used in Qt")
    pyinstaller_version = _copy_distribution_license("PyInstaller", licenses_dir,
                                                      "PyInstaller-COPYING.txt")
    hooks_version = _copy_distribution_license("pyinstaller-hooks-contrib", licenses_dir,
                                                "PyInstaller-hooks-contrib-LICENSE.txt")

    for name, package in sorted(linux_packages.items()):
        destination = licenses_dir / f"Ubuntu-{re.sub(r'[^A-Za-z0-9.-]', '-', name)}.copyright"
        if package["copyrightPath"].is_file() and not destination.exists():
            shutil.copy2(package["copyrightPath"], destination)
        system_files.append(f"- {package['name']} {package['version']} (source: {package['source']} {package['sourceVersion']}) — {destination.name}; {package['url']}")

    components = _component_records(native_records, linux_packages)
    components["pyinstaller"]["version"] = pyinstaller_version
    components["pyinstaller-hooks-contrib"]["version"] = hooks_version
    revision = _revision()
    source = f"https://github.com/JaviMaciasG/PhD-TFM-TFG-LatexTemplate/tree/{revision}/ConfigEditor"
    source_lines = [
        "Corresponding source for this package",
        "======================================",
        f"Repository revision recorded for provenance: {source}",
        "The accompanying SOURCE/ConfigEditor-source.zip contains the editor source files selected from the same working tree used to build this package.",
        "",
        "Upstream source and license references",
        "======================================",
        "- CPython: https://github.com/python/cpython (PSF-2.0)",
        "- Qt for Python / Shiboken: https://code.qt.io/cgit/pyside/pyside-setup.git/ (GPL-3.0-only option selected for distribution)",
        "- Qt and third-party license information: https://doc.qt.io/qtforpython-6/licenses.html",
        "- OpenSSL: https://github.com/openssl/openssl (Apache-2.0)",
        "- PyInstaller: https://github.com/pyinstaller/pyinstaller",
        "- PyInstaller Community Hooks: https://github.com/pyinstaller/pyinstaller-hooks-contrib",
        "- ICU: https://github.com/unicode-org/icu (Unicode-3.0)",
    ]
    (bundle / "SOURCE-CODE.txt").write_text("\n".join(source_lines) + "\n", encoding="utf-8")
    notice_lines = [
        "THIRD-PARTY NOTICES",
        "===================",
        "This application package includes or bundles the components listed below. License selection for PySide6/Qt is the GPL-3.0-only option. The SPDX inventory records package files and hashes; NOASSERTION means no per-file conclusion is made by the generator.",
        "",
        f"Editor source revision: {revision}",
        f"Target package: {target}",
        "",
    ]
    for component in (components[key] for key in sorted(components) if not key.startswith("linux:")):
        notice_lines.extend((f"{component['name']} — {component['version']}",
                             f"License: {component['license']}", f"Copyright: {component['copyright']}",
                             f"Source: {component['source']}", ""))
    if system_files:
        notice_lines.extend(("Bundled Ubuntu/Debian system libraries", "------------------------------------", *system_files, ""))
    if target == "windows-x64":
        notice_lines.extend(("Removed app-local Windows system DLLs", "----------------------------------",
                             ", ".join(removed_windows) if removed_windows else "None", ""))
        if windows_redist_authorized:
            windows_runtime_notice = (
                "The app-local Microsoft Visual C++ runtime files are copied unmodified from the official "
                "Visual Studio 2022 VC\\Redist\\MSVC tree after publisher authorization."
            )
        else:
            windows_runtime_notice = (
                "This package does not bundle app-local Microsoft Visual C++ runtime DLLs. The user must "
                "install the official Microsoft Visual C++ 2015–2022 Redistributable for x64 before launch; "
                "see LEEME-YA.txt."
            )
        notice_lines.extend(("Windows compatibility", "----------------------",
                             "This build targets Windows 10 or later and removes local copies of Windows API-set and Universal CRT system DLLs. " + windows_runtime_notice,
                             "", "Microsoft Visual Studio redistribution terms: https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution",
                             "Universal CRT deployment information: https://learn.microsoft.com/en-us/cpp/windows/universal-crt-deployment?view=msvc-170", ""))
    notice_lines.extend(("Detailed notices for bundled Linux dependencies are in LICENSES/Ubuntu-*.copyright.",
                         "The complete Qt for Python licensing page, including applicable Qt components and third-party notices, is in LICENSES/Qt-for-Python-licenses.html.",
                         "The Qt 6 third-party components and license list is in LICENSES/Qt-6-third-party-licenses.html.",
                         "Python's license text is in LICENSES/Python-PSF-2.0.txt; OpenSSL and ICU texts are in LICENSES/Apache-2.0.txt and LICENSES/ICU-Unicode-3.0.txt. The editor's GPL license is in LICENSE.",
                         "PyInstaller bootloader/runtime terms are in LICENSES/PyInstaller-COPYING.txt; Community Hooks terms are in LICENSES/PyInstaller-hooks-contrib-LICENSE.txt.",
                         "The exact source revision and upstream source links are in SOURCE-CODE.txt.", ""))
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(notice_lines), encoding="utf-8")
    (bundle / "SBOM.spdx.json").write_text(json.dumps(_spdx(bundle, target, components, native_records, revision), indent=2) + "\n", encoding="utf-8")
    return {"revision": revision, "nativeFiles": len(native_records), "linuxPackages": len(linux_packages)}


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--target", choices=("linux-x64", "windows-x64", "macos-arm64", "macos-intel"), required=True)
    parser.add_argument("--vc-redist-root", type=Path)
    parser.add_argument("--windows-redist-authorized", action="store_true")
    args = parser.parse_args()
    print(generate_legal_files(args.bundle, args.target, args.vc_redist_root,
                               args.windows_redist_authorized))


if __name__ == "__main__":
    main()
