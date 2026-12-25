.PHONY: release test
export PYTHONDONTWRITEBYTECODE=1
release:
	python3 tools/maps.py
	python3 tools/release.py
	$(MAKE) test

test:
	python3 tests/maps_test.py
	python3 tests/release_test.py
