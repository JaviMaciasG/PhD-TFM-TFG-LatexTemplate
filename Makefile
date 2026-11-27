.DEFAULT_GOAL := all

CONFIG_FILE := Config/myconfig.tex
DEGREES_FILE := Config/degrees.tex
DEGREE_REGISTRY_TOOL := Config/query-degree-registry.sh
PYTHON ?= python3

-include AdminScripts/maintainer.mk

.PHONY: all book anteproyecto paperwork all-documents clean clean-paperwork clean-all-documents \
        sync-git-sources student-distrib help

all: book

book:
	$(MAKE) -C Book

anteproyecto:
	$(MAKE) -C Anteproyecto

define run-paperwork
	degree=$$(sed -n 's/^[[:space:]]*\\newcommand{\\myDegree}{\([^}]*\)}.*/\1/p' "$(CONFIG_FILE)") && \
	work_type=$$(sh "$(DEGREE_REGISTRY_TOOL)" work-type "$$degree" "$(DEGREES_FILE)") || { \
		printf 'ERROR: unknown degree "%s"; check %s.\n' "$$degree" "$(CONFIG_FILE)" >&2; exit 1; \
	}; \
	case "$$work_type" in \
		TFG) directory=PapeleoTFG ;; \
		TFM) directory=PapeleoTFM ;; \
		PhD) directory=PapeleoPHD ;; \
		*) printf 'ERROR: unknown work type "%s" for %s.\n' "$$work_type" "$$degree" >&2; exit 1 ;; \
	esac; \
	if [ ! -f "$$directory/Makefile" ]; then \
		printf 'Paperwork for %s is not included in this copy (%s/).\n' "$$degree" "$$directory" >&2; \
		if [ "$(2)" = skip ]; then exit 0; else exit 1; fi; \
	fi; \
	$(MAKE) -C "$$directory" $(1)
endef

paperwork:
	@$(call run-paperwork,,required)

all-documents: book
	$(MAKE) anteproyecto
	@$(call run-paperwork,,skip)

clean:
	$(MAKE) -C Book clean

clean-paperwork:
	@$(call run-paperwork,clean,required)

clean-all-documents: clean
	$(MAKE) -C Anteproyecto clean
	@$(call run-paperwork,clean,skip)

sync-git-sources:
	@bash Tools/sync-git-sources.sh

student-distrib:
	@"$(PYTHON)" Tools/student-distrib.py

help:
	@printf '%s\n' \
		'make / make all / make book  Generate the main book' \
		'make anteproyecto        Generate the project proposal' \
		'make paperwork           Generate paperwork matching myDegree' \
		'make all-documents       Generate the book, proposal and available paperwork' \
		'make clean               Clean the book build auxiliaries' \
		'make clean-paperwork     Clean the paperwork build auxiliaries' \
		'make clean-all-documents Clean all document build auxiliaries' \
		'make sync-git-sources    Stage the sources required to reproduce user documents' \
		'make student-distrib     Save a portable ZIP of the current project (Python 3)' \
		'make help                List the available targets'
ifneq ($(MAINTAINER_HELP),)
	@printf '\n%s\n' 'Template maintenance:'
	@printf '%s\n' $(MAINTAINER_HELP)
endif
