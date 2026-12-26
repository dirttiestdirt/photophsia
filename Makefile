PREFIX  ?= /usr/local
DESTDIR ?=
BINDIR   = $(DESTDIR)$(PREFIX)/bin
DATADIR  = $(DESTDIR)$(PREFIX)/share
APPDIR   = $(DATADIR)/photopsia

.PHONY: all install uninstall check clean

all:
	@echo "Nothing to build. Run: make install   (PREFIX=/usr for a system install, DESTDIR for packaging)"

install:
	install -Dm755 bin/photopsia                          $(BINDIR)/photopsia
	install -Dm755 share/photopsia/photopsia.py           $(APPDIR)/photopsia.py
	install -Dm644 share/photopsia/photopsia_core.py      $(APPDIR)/photopsia_core.py
	install -Dm644 share/photopsia/photopsia.conf.default $(APPDIR)/photopsia.conf.default
	install -Dm644 share/applications/photopsia.desktop   $(DATADIR)/applications/photopsia.desktop
	install -Dm644 share/man/man1/photopsia.1             $(DATADIR)/man/man1/photopsia.1
	install -Dm644 README.md                              $(DATADIR)/doc/photopsia/README.md
	install -Dm644 LICENSE                                $(DATADIR)/licenses/photopsia/LICENSE

uninstall:
	rm -f  $(BINDIR)/photopsia $(DATADIR)/applications/photopsia.desktop $(DATADIR)/man/man1/photopsia.1
	rm -rf $(APPDIR) $(DATADIR)/doc/photopsia $(DATADIR)/licenses/photopsia

check:
	python3 -m py_compile share/photopsia/photopsia.py share/photopsia/photopsia_core.py
	bash -n bin/photopsia && bash -n install.sh && bash -n uninstall.sh
	@if command -v shellcheck >/dev/null; then shellcheck -S warning bin/photopsia install.sh uninstall.sh && echo "shellcheck ok"; else echo "shellcheck not installed (skipped)"; fi

clean:
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
