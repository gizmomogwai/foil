# Foil Server — build targets
#
# Prerequisites:
#   brew install FiloSottile/musl-cross/musl-cross       (macOS, provides aarch64-linux-musl-gcc)
#   rustup target add aarch64-unknown-linux-musl
#   rustup target add armv7-unknown-linux-musleabihf     (Pi 3 / 32-bit, optional)
#
# On Linux (CI / Raspberry Pi itself):
#   apt-get install musl-tools gcc-aarch64-linux-gnu

BINARY   := foil-server
RELEASE  := target/release/$(BINARY)

# ── Raspberry Pi 4/5 (64-bit OS) ─────────────────────────────────────────────
PI_TARGET   := aarch64-unknown-linux-musl
PI_CC       := aarch64-linux-musl-gcc
PI_OUT      := $(BINARY)-aarch64

# ── Raspberry Pi 3 (32-bit OS) ───────────────────────────────────────────────
PI32_TARGET := armv7-unknown-linux-musleabihf
PI32_CC     := arm-linux-musleabihf-gcc
PI32_OUT    := $(BINARY)-armv7

.PHONY: all build build-pi build-pi32 clean

all: build

build:
	cargo build --release

build-pi:
	CC=$(PI_CC) CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=$(PI_CC) \
	cargo build --release --target $(PI_TARGET)
	cp target/$(PI_TARGET)/release/$(BINARY) $(PI_OUT)
	@echo "Built: $(PI_OUT)  ($$(du -sh $(PI_OUT) | cut -f1))"

build-pi32:
	CC=$(PI32_CC) CARGO_TARGET_ARMV7_UNKNOWN_LINUX_MUSLEABIHF_LINKER=$(PI32_CC) \
	cargo build --release --target $(PI32_TARGET)
	cp target/$(PI32_TARGET)/release/$(BINARY) $(PI32_OUT)
	@echo "Built: $(PI32_OUT)  ($$(du -sh $(PI32_OUT) | cut -f1))"

clean:
	cargo clean
	rm -f $(PI_OUT) $(PI32_OUT)
