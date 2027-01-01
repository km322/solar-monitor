CXXFLAGS ?= -O1 -g
FLAGS := -std=c++17 -fno-exceptions -fno-rtti -Wall -Wextra -Wshadow -Werror -Iinclude
SANITIZE := -fsanitize=address,undefined -fno-sanitize=null,nonnull-attribute,returns-nonnull-attribute \
	-fno-sanitize-recover=all
BUILD := build

HEADERS := $(wildcard include/solar/*.hpp src/*.hpp)
OBJECTS := $(patsubst src/%.cpp,$(BUILD)/%.o,$(wildcard src/*.cpp))
TESTS := $(patsubst tests/%.cpp,$(BUILD)/%,$(wildcard tests/test_*.cpp))
SUPPORT := $(wildcard tests/*.hpp)
RUNS := $(TESTS:%=%.run)
HEADER_CHECKS := $(HEADERS:%=%.check)

.PHONY: test host headers clean $(RUNS) $(HEADER_CHECKS)

test: $(RUNS)

$(RUNS): %.run: %
	$<

host: $(BUILD)/host $(BUILD)/pge_host

headers: $(HEADER_CHECKS)

$(HEADER_CHECKS): %.check: %
	$(CXX) $(FLAGS) -fsyntax-only -include $< -x c++ /dev/null

$(BUILD)/%.o: src/%.cpp $(HEADERS) | $(BUILD)
	$(CXX) $(FLAGS) $(CXXFLAGS) $(SANITIZE) -c $< -o $@

$(BUILD)/libsolar_core.a: $(OBJECTS)
	rm -f $@
	ar rcs $@ $^

$(BUILD)/test_%: tests/test_%.cpp $(SUPPORT) $(BUILD)/libsolar_core.a
	$(CXX) $(FLAGS) $(CXXFLAGS) $(SANITIZE) $< -L$(BUILD) -lsolar_core -o $@

$(BUILD)/dashboard_files.inc: ../../tools/embed_dashboard.py ../../../../solar_monitor/__init__.py ../../../../solar_monitor/web.py \
		$(shell find ../../../../solar_monitor/static -type f)
	python3 $< $(BUILD)

$(BUILD)/pge_host: tests/pge_host.cpp $(SUPPORT) $(BUILD)/libsolar_core.a
	$(CXX) $(FLAGS) $(CXXFLAGS) $(SANITIZE) $< -L$(BUILD) -lsolar_core -o $@

$(BUILD)/host: tests/host.cpp $(SUPPORT) $(BUILD)/dashboard_files.inc $(BUILD)/libsolar_core.a
	$(CXX) $(FLAGS) $(CXXFLAGS) $(SANITIZE) -I$(BUILD) $< -L$(BUILD) -lsolar_core -o $@

$(BUILD):
	mkdir -p $@

clean:
	rm -rf $(BUILD)
