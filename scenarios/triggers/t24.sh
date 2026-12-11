#!/usr/bin/env bash
# Test Book scenario t24: one command, one log in logs/ (LOG_DIR overrides).
cd "$(dirname "$0")/../../brain" && LOG_DIR="${LOG_DIR:-../logs}" exec uv run brain scenario t24 "$@"
