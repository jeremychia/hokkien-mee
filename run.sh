#!/usr/bin/env bash
# run.sh — Run the hokkien-mee extraction and mapping pipeline.
#
# Usage:
#   ./run.sh              Run all steps (extract, download images, map)
#   ./run.sh extract      Extract posts only
#   ./run.sh images       Download images only
#   ./run.sh classify     Classify images only
#   ./run.sh names        Find stall names (text + storefront signage)
#   ./run.sh press        Find food-site articles that mention the stalls
#   ./run.sh prices       Find prices (press, price-board photos, posts) with dates
#   ./run.sh map          Generate map only
#   ./run.sh all          Run all steps above (same as no argument), does not publish
#   ./run.sh publish      Commit and push changes to GitHub 

#
# Options are passed through to the underlying scripts.
# For example:
#   ./run.sh extract --pages 20 --debug

set -euo pipefail
cd "$(dirname "$0")"

# ---------- helpers ----------
RED='\033[0;31m'
GREEN='\033[0;32m'
BOLD='\033[1m'
NC='\033[0m' # No Color

info()  { echo -e "${BOLD}▸ $1${NC}"; }
ok()    { echo -e "${GREEN}✓ $1${NC}"; }
err()   { echo -e "${RED}✗ $1${NC}" >&2; }

# ---------- pre-flight checks ----------
preflight() {
    if ! command -v uv &>/dev/null; then
        err "uv not found. Install it: https://docs.astral.sh/uv/getting-started/installation/"
        exit 1
    fi

    if [ ! -f "facebook_cookies.txt" ]; then
        err "facebook_cookies.txt not found. See README.md for setup instructions."
        exit 1
    fi

    if [ ! -f "secrets/secrets.py" ]; then
        err "secrets/secrets.py not found. See README.md for OneMap setup."
        exit 1
    fi
}

# ---------- steps ----------
step_extract() {
    info "Extracting posts from Facebook group..."
    uv run python extractor/extract_group.py "$@"
    ok "Extraction complete → output/group_posts.json"
}

step_download_images() {
    info "Downloading images..."
    uv run python extractor/download_images.py
    ok "Images downloaded → output/images/"
}

step_classify_images() {
    info "Classifying images..."
    uv run python extractor/classify_images.py --input output/group_posts.json --output output/image_labels.json --csv output/image_labels.csv --report output/image_classification_report.md --preview 10
    ok "Images classified → output/image_labels.json"
}

step_names() {
    info "Finding stall names (text + storefront signage)..."
    uv run python extractor/stall_names.py "$@"
    ok "Stall names → output/derived/stall_names.json"
}

step_press() {
    info "Searching food sites for press coverage..."
    uv run python extractor/press.py "$@"
    ok "Press coverage → output/derived/press.json"
}

step_prices() {
    info "Reading prices from press, price boards and posts..."
    uv run python extractor/prices.py "$@"
    ok "Prices → output/derived/prices.json"
}

step_map() {
    info "Geocoding locations and building map..."
    uv run python extractor/map_posts.py
    ok "Map generated → docs/index.html"
}

step_publish() {
    info "Publishing changes (commit + push)..."
    git add -A
    if git diff --cached --quiet; then
        info "No changes to commit"
    else
        git commit -m "chore: update for $(date +%F)"
    fi
    git push
    ok "Publish complete"
}

# ---------- main ----------
main() {
    local cmd="${1:-all}"
    
    # If first arg starts with -, treat it as "all" with options
    if [[ "$cmd" == -* ]]; then
        cmd="all"
    else
        shift 2>/dev/null || true  # Remove the command from args
    fi

    case "$cmd" in
        extract)
            preflight
            step_extract "$@"
            ;;
        images)
            preflight
            step_download_images
            ;;
        classify)
            preflight
            step_classify_images
            ;;
        names)
            preflight
            step_names "$@"
            ;;
        press)
            step_press "$@"
            ;;
        prices)
            step_prices "$@"
            ;;
        map)
            preflight
            step_map
            ;;
        publish)
            preflight
            step_publish
            ;;
        all)
            preflight
            step_extract "$@"
            echo
            step_download_images
            echo
            step_classify_images
            echo
            step_names
            echo
            step_press
            echo
            step_prices
            echo
            step_map
            ;;
        -h|--help|help)
            sed -n '2,16p' "$0" | sed 's/^#[[:space:]]*//'
            ;;
        *)
            err "Unknown command: $cmd"
            echo "Usage: ./run.sh [extract|images|classify|names|press|prices|map|publish|all|help]"
            exit 1
            ;;
    esac
}

main "$@"
