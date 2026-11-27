"""Save the current template project as a portable source ZIP."""

from datetime import datetime
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import NamedTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile


MAINTAINER_PATHS = {
    ".github", "AdminScripts", "ConfigEditor", "Deprecated", "Documentation", "TeachingSlides",
    "UsefulDocs", "Distrib", "docs", "normativas", "README-en.md", "README.yaml", "README.pdf",
    "TYPESETTING-STYLES-COMPARISON.pdf",
}
LOCAL_PATHS = {
    ".git", ".git-secret", ".DS_Store", "Thumbs.db", "__pycache__", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".venv", ".venv-package", ".myconfig-backups",
    "pdf_dia_done", "pdf_svg_done", "pdf_eps_done",
}
TEX_AUXILIARIES = (
    ".aux", ".log", ".fls", ".fdb_latexmk", ".bcf", ".blg", ".bbl", ".run.xml", ".synctex.gz",
    ".synctex", ".toc", ".lof", ".lot", ".loa", ".lol", ".vdo", ".out", ".acn", ".acr", ".alg",
    ".glo", ".gls", ".glg", ".glsdefs", ".ist", ".idx", ".ind", ".ilg", ".sbl", ".slg", ".slo",
    ".sls", ".sym", ".nav", ".snm", ".vrb",
)
AMBIGUOUS_AUXILIARIES = {".log", ".out", ".alg", ".idx", ".ind", ".sym"}
PREPARE_BACKUP = re.compile(r"\.\d{8}-\d{6}(?:-\d+)?-backup")
MAKE_BACKUP = re.compile(r"\d{8}-\d{6}(?:-\d+)?")
BACKUP_PARENTS = {"Book/chapters", "Book/appendix", "Book/chapters/compendium"}
BOOK_FINAL_PDF = re.compile(r"(?:TFG|TFC|TFM|PFC|PhD|RR)-.+-(?:spanish|english)(?:-.*)?\.pdf")
PAPERWORK_DIRS = {"PapeleoTFG", "PapeleoTFM", "PapeleoPHD"}


def excluded(relative, full_path, template_checkout):
    name = relative.name
    if name in LOCAL_PATHS or PREPARE_BACKUP.fullmatch(name):
        return True
    suffix = next((suffix for suffix in TEX_AUXILIARIES if name.endswith(suffix)), None)
    if suffix and (
        suffix not in AMBIGUOUS_AUXILIARIES
        or full_path.with_name(name[:-len(suffix)] + ".tex").is_file()
    ):
        return True
    if name.startswith(".myconfig-") and name.endswith(".tmp"):
        return True
    if relative.parent.as_posix() in BACKUP_PARENTS and MAKE_BACKUP.fullmatch(name):
        return True
    if len(relative.parts) == 1:
        return (
            (template_checkout and name in MAINTAINER_PATHS)
            or (name.startswith("student-project-") and name.endswith(".zip"))
            or (name.startswith(".student-project-") and name.endswith(".tmp"))
            or (name.startswith("03-PhDTFMTFG-LaTeX-Template") and name.endswith((".zip", ".tgz")))
        )
    if relative.parent.as_posix() in {"Book", "Anteproyecto"}:
        stem = "book" if relative.parent.name == "Book" else "anteproyecto"
        if name in {stem + suffix for suffix in (
            ".pdf", "-compressed.pdf", "-flatten.tex", "-flatten-diff.tex", "-flatten-diff.pdf",
        )}:
            return True
        if stem == "book" and BOOK_FINAL_PDF.fullmatch(name):
            return True
    if relative.parts[0] in PAPERWORK_DIRS and relative.suffix == ".pdf":
        document_prefix = relative.parts[0][len("Papeleo"):] + "-"
        return name.startswith(document_prefix) and full_path.with_suffix(".tex").is_file()
    return False


def project_entries(root):
    template_checkout = (root / "AdminScripts/maintainer.mk").is_file()

    def walk(directory):
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(root)
            if excluded(relative, path, template_checkout):
                continue
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or (
                getattr(info, "st_reparse_tag", 0) == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", None)
            ):
                raise ValueError(f"Symbolic link or junction not archived: {relative}")
            if stat.S_ISDIR(info.st_mode):
                yield path, relative
                yield from walk(path)
            elif stat.S_ISREG(info.st_mode):
                yield path, relative
            else:
                raise ValueError(f"Unsupported file type: {relative}")

    return walk(root)


def write_project_archive(root, timestamp=None):
    for marker in ("Makefile", "Config/myconfig.tex", "Book/book.tex"):
        if not (root / marker).is_file():
            raise ValueError(f"Run this command in the root of a template project (missing {marker}).")
    stamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    output = root / f"student-project-{stamp}.zip"
    with NamedTemporaryFile(dir=root, prefix=".student-project-", suffix=".tmp", delete=False) as file:
        temporary = Path(file.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED, strict_timestamps=False) as archive:
            for path, relative in project_entries(root):
                archive.write(path, relative.as_posix())
        if os.name == "nt":
            # On Windows, rename refuses to overwrite an existing destination.
            temporary.rename(output)
        else:
            # Publish the completed ZIP atomically without replacing an earlier snapshot.
            os.link(temporary, output)
    finally:
        if temporary.exists():
            temporary.unlink()
    return output


def main():
    print("This ZIP may contain personal data. Keep it private and do not attach it to a public issue or PR.",
          flush=True)
    try:
        output = write_project_archive(Path.cwd())
    except FileExistsError:
        print("ERROR: a snapshot for this second already exists. Try again in a moment.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"Project snapshot: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
