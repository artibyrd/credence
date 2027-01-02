# ==============================================================================
# 6. Ecosystem Release Lifecycle [release]
# ==============================================================================

# Synchronize semantic version across all 7 manifests, badges, and documentation
[group('release')]
sync-version version: (preflight "poetry")
    #!/usr/bin/env bash
    set -euo pipefail
    RAW="{{version}}"
    VER="${RAW#v}"
    if [[ ! "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo -e "\033[1;31m❌ Invalid semver '${RAW}'. Expected X.Y.Z (or vX.Y.Z).\033[0m"
        exit 1
    fi
    echo "Syncing ecosystem version to ${VER}..."
    poetry version "$VER"
    sed -i -E "s/__version__ = \"[^\"]+\"/__version__ = \"${VER}\"/" credence/__init__.py
    sed -i -E "s/export const CURRENT_ECOSYSTEM_VERSION = 'v[^']+';/export const CURRENT_ECOSYSTEM_VERSION = 'v${VER}';/" ../credence-docs/app.js
    sed -i -E "s/export const CREDENCE_VERSION = \"v[^\"]+\";/export const CREDENCE_VERSION = \"v${VER}\";/" web/assets/credence-workstation.js
    sed -i -E "s/version: 'v[^']+'/version: 'v${VER}'/" ../credence-docs/assets/credence-widget.js web/assets/credence-widget.js
    find web ../credence-docs -name "*.html" -exec sed -i -E "s/<span class=\"badge\"([^>]*)>v[^<]+<\/span>/<span class=\"badge\"\1>v${VER}<\/span>/g" {} +
    sed -i -E "s/v[0-9]+\.[0-9]+\.[0-9]+ Stable/v${VER} Stable/" web/credence.run/index.html
    sed -i -E "s/\"version\": \"[^\"]+\"/\"version\": \"${VER}\"/" ../credence-agent/plugin.json
    sed -i -E "s/>v[0-9]+\.[0-9]+\.[0-9]+</>v${VER}</g" web/assets/og-card.svg ../credence-docs/assets/og-card.svg
    poetry run credence audit-docs --verify-changed --base main
    just render-assets
    poetry run python -m pytest tests/governance/test_docs_integrity.py -k "test_ecosystem_version_parity or test_social_sharing_open_graph_parity or test_roadmap_pure_forward_looking_and_horizon_integrity or test_docs_attestation_and_manifest_version_parity"
    echo -e "\033[1;32m✅ All 7 ecosystem version manifests, changed docs attestations, roadmap purity, and social preview assets synchronized to ${VER}.\033[0m"
    echo -e "\033[1;33m⚠️ GUARDRAIL: Ensure 'docs/changelog.md' (## [${VER}]) AND 'docs/roadmap.md' are updated before running 'just release'.\033[0m"
    echo -e "\033[1;36m💡 NEXT STEP: If working on a feature branch, run 'just pr-create <title>'. If releasing on main, run 'just release ${VER} <msg>'.\033[0m"

# Render Web Open Graph card asset
[private]
render-og-web:
    @rsvg-convert -w 1200 -h 630 web/assets/og-card.svg -o web/assets/og-card.png

# Render Docs Open Graph card asset
[private]
render-og-docs:
    @rsvg-convert -w 1200 -h 630 ../credence-docs/assets/og-card.svg -o ../credence-docs/assets/og-card.png

# Render all vector SVG social sharing cards in parallel via rsvg-convert
[group('release')]
[parallel]
render-assets: render-og-web render-og-docs
    @echo -e "\033[1;32m✅ High-resolution 1200x630 social preview cards rendered in parallel.\033[0m"

# Push annotated vX.Y.Z release tags in strict topological order (sandbox-clean network step)
[group('release')]
tag-push version:
    #!/usr/bin/env bash
    set -euo pipefail
    RAW="{{version}}"
    VER="${RAW#v}"
    if [[ ! "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo -e "\033[1;31m❌ Invalid semver '${RAW}'. Expected X.Y.Z (or vX.Y.Z).\033[0m"
        exit 1
    fi
    for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
        [ -d "$r" ] || continue
        if [ -n "$(cd "$r" && git status --porcelain)" ]; then
            echo -e "\033[1;31m❌ Error: $(basename "$r") has uncommitted changes. Per inv-commit-before-deploy, release from a clean merged main.\033[0m"
            exit 1
        fi
    done
    CURRENT_VER=$(poetry version -s)
    if [ "$CURRENT_VER" != "$VER" ]; then
        echo -e "\033[1;31m❌ Error: main is at v${CURRENT_VER}, not v${VER}. Run 'just sync-version ${VER}' on your feature branch PR before merging.\033[0m"
        exit 1
    fi
    for r in "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent" "{{_ecosystem_root}}/credence"; do
        [ -d "$r" ] || continue
        echo "=== Pushing tag v${VER} for $(basename "$r") ==="
        (cd "$r" && git push origin "v${VER}")
    done
    echo -e "\033[1;32m🚀 Release v${VER} tags pushed in topological order (credence-docs -> credence-agent -> credence).\033[0m"

# Execute full atomic ecosystem release pipeline on merged, version-synced main
[group('release')]
[confirm('⚠️ Are you sure you want to execute an ATOMIC ECOSYSTEM RELEASE?')]
release version message: (auth-check "gh")
    #!/usr/bin/env bash
    set -euo pipefail
    RAW="{{version}}"
    VER="${RAW#v}"
    if [[ ! "$VER" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
        echo -e "\033[1;31m❌ Invalid semver '${RAW}'. Expected X.Y.Z (or vX.Y.Z).\033[0m"
        exit 1
    fi
    for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
        [ -d "$r" ] || continue
        if [ -n "$(cd "$r" && git status --porcelain)" ]; then
            echo -e "\033[1;31m❌ Error: $(basename "$r") has uncommitted changes. Per inv-commit-before-deploy, release from a clean merged main.\033[0m"
            exit 1
        fi
    done
    CURRENT_VER=$(poetry version -s)
    if [ "$CURRENT_VER" != "$VER" ]; then
        echo -e "\033[1;31m❌ Error: main is at v${CURRENT_VER}, not v${VER}. Run 'just sync-version ${VER}' on your feature branch PR before merging.\033[0m"
        exit 1
    fi
    just check
    just git-tag "$VER"
    just tag-push "$VER"
    echo -e "\033[1;32m🚀 Full Ecosystem Release v${VER} ({{message}}) Tags Pushed in Topological Order! Continuous deployment is being orchestrated by GitHub Actions.\033[0m"
    echo -e "\033[1;36m💡 NEXT STEP: 1. Monitor Prod CI/CD ('just ci-watch' / 'gh run watch') -> 2. Probe Prod endpoints (curl -sSL) -> 3. Append walkthrough.md -> 4. Trigger '/learn'.\033[0m"
