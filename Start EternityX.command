#!/bin/zsh -f
# Only pass the Beta settings. Do not inherit credentials or other EternityX instances.
set -eu
cd "${0:A:h}"
default="$HOME/Library/Application Support/EternityX"
exec /usr/bin/env -i HOME="$HOME" LANG=en_US.UTF-8 PATH=/usr/bin:/bin:/usr/sbin:/sbin \
  ETERNITYX_PROFILE="${ETERNITYX_PROFILE:-$default}" \
  ETERNITYX_BUILD_CACHE="${ETERNITYX_BUILD_CACHE:-$HOME/Downloads/Cache/EternityX}" \
  ETERNITYX_FLASH_URL="${ETERNITYX_FLASH_URL:-}" \
  ETERNITYX_FLASH_MODEL="${ETERNITYX_FLASH_MODEL:-}" \
  ETERNITYX_ASTRA_URL="${ETERNITYX_ASTRA_URL:-}" \
  ETERNITYX_ASTRA_MODEL="${ETERNITYX_ASTRA_MODEL:-}" \
  ETERNITYX_REDACT_NAMES="${ETERNITYX_REDACT_NAMES:-}" \
  ETERNITYX_OWNER="${ETERNITYX_OWNER:-}" \
  ETERNITYX_PROJECT="${ETERNITYX_PROJECT:-}" \
  ETERNITYX_PORT="${ETERNITYX_BETA_PORT:-19745}" /bin/zsh -f scripts/mac.sh
