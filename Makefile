.PHONY: build install test icon run

build:    ## Build build/Diskkeeper.app
	@scripts/build.sh

install:  ## Build, copy to /Applications and open it
	@scripts/build.sh install

run:      ## Build and open the app from build/ (engine from the bundle)
	@scripts/build.sh && open build/Diskkeeper.app

test:     ## Python engine tests
	@cd diskkeeper && python3 -m unittest discover -s tests

icon:     ## Regenerate mac/AppIcon.icns
	@mkdir -p build
	@swiftc -O scripts/icon/main.swift -o build/make-icon
	@build/make-icon build/AppIcon.iconset
	@iconutil -c icns build/AppIcon.iconset -o mac/AppIcon.icns
	@echo "Wrote mac/AppIcon.icns"
