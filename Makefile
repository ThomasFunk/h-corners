PREFIX ?= /usr/local
BINDIR ?= $(PREFIX)/bin
DATADIR ?= $(PREFIX)/share/h-corners
DESTDIR ?=

PYTHON ?= python3

INSTALL ?= install
RM ?= rm -rf

.PHONY: all install uninstall reinstall

all:
	@echo "Nothing to build. Use: make install"

install:
	$(INSTALL) -d "$(DESTDIR)$(DATADIR)"
	$(INSTALL) -d "$(DESTDIR)$(BINDIR)"
	$(INSTALL) -m 755 hcorners.py "$(DESTDIR)$(DATADIR)/hcorners.py"
	$(INSTALL) -m 644 hcorners.conf "$(DESTDIR)$(DATADIR)/hcorners.conf"
	cp -r locale "$(DESTDIR)$(DATADIR)/"
	cp -r protocols "$(DESTDIR)$(DATADIR)/"
	printf '%s\n' '#!/usr/bin/env sh' \
		'exec "$(PYTHON)" "$(DATADIR)/hcorners.py" "$$@"' \
		> "$(DESTDIR)$(BINDIR)/hcorners"
	chmod 755 "$(DESTDIR)$(BINDIR)/hcorners"

uninstall:
	$(RM) "$(DESTDIR)$(BINDIR)/hcorners"
	$(RM) "$(DESTDIR)$(DATADIR)"

reinstall: uninstall install
