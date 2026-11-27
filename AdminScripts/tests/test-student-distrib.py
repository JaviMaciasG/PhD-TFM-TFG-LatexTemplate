#!/usr/bin/env python3
"""Exercise the shared Makefile and student ZIP without a LaTeX installation."""

from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile


REPO = Path(__file__).resolve().parents[2]


class StudentDistributionTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="student project ")
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        for file in ("Makefile", "Tools/student-distrib.py", "Config/query-degree-registry.sh", "Config/degrees.tex"):
            target = self.project / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(REPO / file, target)
        for component in ("Book", "Anteproyecto", "PapeleoTFG", "PapeleoTFM"):
            self.put(f"{component}/Makefile", f"all:\n\t@echo BUILD:{component}\n"
                                             f"clean:\n\t@echo CLEAN:{component}\n")
        self.put("Book/book.tex", "% Test book\n")
        self.set_degree("GIEC")

    def put(self, relative, text="fixture"):
        target = self.project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def set_degree(self, degree):
        self.put("Config/myconfig.tex", f"\\newcommand{{\\myDegree}}{{{degree}}} % Inline comment\n")

    def make(self, *targets):
        return subprocess.run(["make", "-s", "-j4", *targets], cwd=self.project,
                              capture_output=True, text=True, encoding="utf-8")

    def test_shared_targets_and_maintainer_help(self):
        result = self.make()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("BUILD:Book\n", result.stdout)
        help_text = self.make("help").stdout
        self.assertIn("make student-distrib", help_text)
        for target in ("README.pdf", "distrib", "public-samples", "publish-dropbox"):
            self.assertNotIn(f"make {target}", help_text)
            self.assertNotEqual(0, self.make(target).returncode)
        self.assertEqual(["BUILD:Book", "BUILD:Anteproyecto", "BUILD:PapeleoTFG"],
                         self.make("all-documents").stdout.splitlines())
        self.assertEqual(["CLEAN:Book", "CLEAN:Anteproyecto", "CLEAN:PapeleoTFG"],
                         self.make("clean-all-documents").stdout.splitlines())
        self.set_degree("MUIE")
        self.assertEqual("BUILD:PapeleoTFM\n", self.make("paperwork").stdout)
        self.set_degree("PHDUAH")
        for target in ("paperwork", "clean-paperwork"):
            result = self.make(target)
            self.assertNotEqual(0, result.returncode)
            self.assertIn("Paperwork for PHDUAH is not included", result.stderr)
        for target in ("all-documents", "clean-all-documents"):
            result = self.make(target)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertIn("Paperwork for PHDUAH is not included", result.stderr)
        self.set_degree("UNKNOWN")
        self.assertIn('unknown degree "UNKNOWN"', self.make("all-documents").stderr)
        self.put("PapeleoTFG/Makefile", "all:\n\t@false\n")
        self.set_degree("GIEC")
        self.assertNotEqual(0, self.make("all-documents").returncode)

        self.put("AdminScripts/maintainer.mk", (REPO / "AdminScripts/maintainer.mk").read_text())
        help_text = self.make("help").stdout
        self.assertIn("Template maintenance:", help_text)
        self.assertIn("make publish-dropbox", help_text)
        self.put("README.md")
        self.put("README.yaml")
        self.put("Book/figures/manual/texstudio-build-and-view-16.png")
        self.assertIn("pandoc README.yaml", self.make("-n", "README.pdf").stdout)
        self.assertEqual("BUILD:Book\n", self.make().stdout)

    def test_snapshot_keeps_inputs_and_excludes_generated_debris(self):
        include = ("docs/notes.md", "Datos con espacios/measurements.log", "Book/chapters/inactive.tex",
                   "Book/figures/esquema propio.pdf", "Book/diagrams/example.svg", "Book/diagrams/example.pdf",
                   "Book/publications/paper.pdf", "Book/book-flatten-snapshot.tex", "PapeleoTFG/attachment.pdf")
        exclude = (".git/config", "Book/book.pdf", "Book/book.log", "Book/book-flatten-diff.tex",
                   "Book/TFG-GIEC-Apellido-Nombre-spanish-compressed.pdf", "Book/pdf_svg_done",
                   "Book/chapters/20261122-120000-1/old.tex", "Book/.20261122-120000-backup/old.tex",
                   "PapeleoTFG/TFG-Form.pdf", "student-project-20000101-000000.zip")
        for file in (*include, *exclude, "PapeleoTFG/TFG-Form.tex", "PapeleoTFG/attachment.tex"):
            self.put(file)
        # A student's docs/ directory isn't the template's Pages site.
        result = self.make("student-distrib", f"PYTHON={sys.executable}")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("may contain personal data", result.stdout)
        files = list(self.project.glob("student-project-*.zip"))
        name = re.compile(r"student-project-\d{8}-\d{6}\.zip")
        snapshot, = (path for path in files if path.name != Path(exclude[-1]).name and name.fullmatch(path.name))
        with ZipFile(snapshot) as archive:
            self.assertIsNone(archive.testzip())
            self.assertTrue(set(include) <= set(archive.namelist()))
            self.assertTrue(set(exclude).isdisjoint(archive.namelist()))
            for path in include:
                self.assertEqual((self.project / path).read_bytes(), archive.read(path))

        script = runpy.run_path(str(self.project / "Tools/student-distrib.py"))
        original = snapshot.read_bytes()
        timestamp = snapshot.stem[len("student-project-"):]
        with self.assertRaises(FileExistsError):
            script["write_project_archive"](self.project, timestamp)
        self.assertEqual(original, snapshot.read_bytes())
        self.assertFalse(list(self.project.glob(".student-project-*.tmp")))

    def test_snapshot_rejects_symlink_without_leaving_an_archive(self):
        (self.project / "external").symlink_to(REPO / "LICENSE")
        result = self.make("student-distrib", f"PYTHON={sys.executable}")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("Symbolic link or junction not archived: external", result.stderr)
        self.assertFalse(list(self.project.glob("student-project-*.zip")))
        self.assertFalse(list(self.project.glob(".student-project-*.tmp")))


if __name__ == "__main__":
    unittest.main()
