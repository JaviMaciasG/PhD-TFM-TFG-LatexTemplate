DROPBOX_DISTRIBUTION_DIR ?= $(HOME)/Dropbox/PhDTFMTFG-LaTeX-Template
MAINTAINER_HELP := \
	'make README.pdf          Render the introductory guide' \
	'make distrib             Build and validate the official student ZIP and TGZ' \
	'make public-samples      Build the public PDF examples' \
	'make publish-dropbox     Publish the official distribution and examples'

.PHONY: distrib public-samples publish-dropbox

# Omit the Markdown title before shifting headings so YAML keeps its own title.
README.pdf: README.md README.yaml Book/figures/manual/texstudio-build-and-view-16.png
	sed '1{/^# /d;}' $< | pandoc README.yaml - -f markdown -t pdf -o $@ --shift-heading-level-by=-1 --metadata lang=es --variable urlcolor=blue --number-sections --table-of-contents --highlight-style kate -V colorlinks -V geometry:"top=2cm, bottom=1.5cm, left=2cm, right=2cm" --toc-depth=4

distrib:
	@command -v pymupdf >/dev/null 2>&1 || { echo "ERROR: pymupdf is required to generate the distribution; install or enable it in PATH first." >&2; exit 1; }
	$(MAKE) -C Documentation pdfs
	@bash AdminScripts/go.build-distribution.sh

public-samples:
	@bash AdminScripts/go.gen-public-sample-pdfs.sh

publish-dropbox:
	@test -d "$(DROPBOX_DISTRIBUTION_DIR)" || { echo "ERROR: Dropbox destination directory does not exist: $(DROPBOX_DISTRIBUTION_DIR)" >&2; exit 1; }
	@test -w "$(DROPBOX_DISTRIBUTION_DIR)" || { echo "ERROR: Dropbox destination is not writable: $(DROPBOX_DISTRIBUTION_DIR)" >&2; exit 1; }
	@command -v rsync >/dev/null 2>&1 || { echo "ERROR: rsync is required for publication." >&2; exit 1; }
	$(MAKE) distrib
	@bash AdminScripts/go.gen-public-sample-pdfs.sh \
		--destination "$(DROPBOX_DISTRIBUTION_DIR)" \
		--include-distribution
