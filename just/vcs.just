# ==============================================================================
# 4. Version Control, Staged PR Triad & Governance [vcs: safe & gated]
# ==============================================================================

_ecosystem_root := parent_directory(justfile_directory())

# Display git status across all 3 ecosystem repositories (credence, docs, agent)
[group('vcs: safe')]
status:
    #!/usr/bin/env bash
    set -euo pipefail
    REPOS=("{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent")
    for r in "${REPOS[@]}"; do
        [ -d "$r" ] || continue
        echo "=== Git Status: $(basename "$r") ==="
        (cd "$r" && git status -s)
    done

# Display uncommitted diffs across ecosystem repositories
[group('vcs: safe')]
git-diff repo="all":
    #!/usr/bin/env bash
    set -euo pipefail
    case "{{repo}}" in
        all)
            for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
                [ -d "$r" ] || continue
                echo "=== Git Diff: $(basename "$r") ==="
                (cd "$r" && git diff)
            done
            ;;
        credence|docs|agent)
            TARGET_DIR="{{_ecosystem_root}}/{{repo}}"
            if [ "{{repo}}" = "docs" ]; then TARGET_DIR="{{_ecosystem_root}}/credence-docs"; fi
            if [ "{{repo}}" = "agent" ]; then TARGET_DIR="{{_ecosystem_root}}/credence-agent"; fi
            (cd "$TARGET_DIR" && git diff)
            ;;
        *)
            echo "❌ Unknown repo target '{{repo}}'. Valid options: all, credence, docs, agent."
            exit 1
            ;;
    esac

# Display compact commit history across ecosystem repositories
[group('vcs: safe')]
git-log n="10" repo="all":
    #!/usr/bin/env bash
    set -euo pipefail
    case "{{repo}}" in
        all)
            for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
                [ -d "$r" ] || continue
                echo "=== Recent Commits: $(basename "$r") (limit: {{n}}) ==="
                (cd "$r" && git log -n {{n}} --oneline)
            done
            ;;
        credence|docs|agent)
            TARGET_DIR="{{_ecosystem_root}}/{{repo}}"
            if [ "{{repo}}" = "docs" ]; then TARGET_DIR="{{_ecosystem_root}}/credence-docs"; fi
            if [ "{{repo}}" = "agent" ]; then TARGET_DIR="{{_ecosystem_root}}/credence-agent"; fi
            (cd "$TARGET_DIR" && git log -n {{n}} --oneline)
            ;;
        *)
            echo "❌ Unknown repo target '{{repo}}'. Valid options: all, credence, docs, agent."
            exit 1
            ;;
    esac

# Display active checked-out branch across all ecosystem repositories
[group('vcs: safe')]
git-branches:
    #!/usr/bin/env bash
    set -euo pipefail
    for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
        [ -d "$r" ] || continue
        BRANCH=$(cd "$r" && git rev-parse --abbrev-ref HEAD)
        echo -e "🌿 \033[1;36m$(basename "$r"):\033[0m $BRANCH"
    done

# View active Pull Request triad status and review approvals
[group('vcs: safe')]
pr-status: (preflight "gh") (auth-check "gh")
    @python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" status

# View detailed markdown summary and diff of open Pull Requests
[group('vcs: safe')]
pr-view pr_num="": (preflight "gh") (auth-check "gh")
    @gh pr view ${pr_num:+"$pr_num"}

# Inspect CI/CD check runs and status on open Pull Requests
[group('vcs: safe')]
pr-checks pr_num="": (preflight "gh") (auth-check "gh")
    @gh pr checks ${pr_num:+"$pr_num"}

# Switch or create feature branch across all 3 ecosystem repositories
[group('vcs: gated')]
branch name:
    #!/usr/bin/env bash
    set -euo pipefail
    for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
        [ -d "$r" ] || continue
        echo "=== Switching branch in $(basename "$r") ==="
        (cd "$r" && (git checkout "{{name}}" 2>/dev/null || git checkout -b "{{name}}"))
    done
    echo -e "\033[1;32m✅ All ecosystem repositories switched to branch '{{name}}'.\033[0m"
    echo -e "\033[1;33m⚠️ GUARDRAIL: Keep modules focused and cohesive (see .agents/overrides/architecture-review.md).\033[0m"
    echo -e "\033[1;36m💡 NEXT STEP: Make discrete edits, commit often ('just commit <msg>'), then run 'just check' and 'just pr-create <title>'.\033[0m"

# Perform incremental verified atomic commit across ecosystem repositories
[group('vcs: gated')]
commit message:
    #!/usr/bin/env bash
    set -euo pipefail
    MSG="{{message}}"
    poetry run python -c "import re, sys; msg = sys.argv[1]; pat = r'^(\[v[0-9]+\.[0-9]+\.[0-9]+\] )?(feat|fix|docs|refactor|test|ci|chore|perf)(\((governance|forensics|mesh|crypto|ui|ops)\))?!?: .+$|^(feat|fix|docs|refactor|test|ci|chore|perf)(\((governance|forensics|mesh|crypto|ui|ops)\))?: .+'; sys.exit(0 if re.match(pat, msg) else (print(f'❌ Error: Commit message violates ecosystem convention:\n   \"{msg}\"\n   Allowed format: <type>(<scope>): <summary> OR <type>: <summary>\n   Allowed types : feat, fix, docs, refactor, test, ci, chore, perf\n   Allowed scopes: (governance), (forensics), (mesh), (crypto), (ui), (ops)') or 1))" "$MSG"
    REPOS=("{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent")
    for r in "${REPOS[@]}"; do
        [ -d "$r" ] || continue
        echo "=== Committing in $(basename "$r") ==="
        (cd "$r" && ([ -z "$(git status --porcelain)" ] || (git add -A && git commit -m "$MSG")))
    done
    echo -e "\033[1;32m✅ All ecosystem changes committed.\033[0m"
    echo -e "\033[1;36m💡 NEXT STEP: Continue discrete edits or run 'just check' then 'just pr-create <title>'.\033[0m"

# Create annotated version tag across all 3 ecosystem repositories
[group('vcs: gated')]
git-tag version:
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
        echo "=== Tagging $(basename "$r") (v${VER}) ==="
        (cd "$r" && git tag -f -a "v${VER}" -m "Release v${VER}")
    done
    echo -e "\033[1;32m✅ Tagged v${VER} across all ecosystem repositories.\033[0m"

# Push current branches and tags to GitHub origin
[group('vcs: gated')]
git-push:
    #!/usr/bin/env bash
    set -euo pipefail
    for r in "{{_ecosystem_root}}/credence" "{{_ecosystem_root}}/credence-docs" "{{_ecosystem_root}}/credence-agent"; do
        [ -d "$r" ] || continue
        CURRENT_BRANCH=$(cd "$r" && git rev-parse --abbrev-ref HEAD)
        echo "=== Pushing $(basename "$r") ($CURRENT_BRANCH) to origin ==="
        (cd "$r" && git push origin "$CURRENT_BRANCH" --follow-tags)
    done
    echo -e "\033[1;32m✅ All ecosystem branches and tags pushed to GitHub.\033[0m"

alias git-sync := git-push

# Create staged Pull Request triad with cross-repo links and automated Dev deployment trigger
[group('vcs: gated')]
pr-create title body_file="": (preflight "gh") (auth-check "gh")
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "{{body_file}}" ]; then
        python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" "create" "{{title}}" --body-file "{{body_file}}"
    else
        python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" "create" "{{title}}"
    fi
    echo -e "\033[1;33m⚠️ GUARDRAIL: Pre-staging version sync invariant requires all 7 manifests to match target version.\033[0m"
    echo -e "\033[1;36m💡 NEXT STEP: 1. Monitor CI/CD ('just ci-watch' / 'gh run watch') -> 2. Verify live Dev deployment -> 3. Update walkthrough.md (Museum Invariant: do NOT wipe earlier phases!) -> 4. Request Mk1 review.\033[0m"

# Update description and companion links across open PR triad
[group('vcs: gated')]
pr-update title body_file="": (preflight "gh") (auth-check "gh")
    #!/usr/bin/env bash
    set -euo pipefail
    if [ -n "{{body_file}}" ]; then
        python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" "update" "{{title}}" --body-file "{{body_file}}"
    else
        python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" "update" "{{title}}"
    fi

# Merge Pull Request triad into main following human Mk1 Eyeball sign-off
[group('vcs: gated')]
pr-merge pr_num="": (preflight "gh") (auth-check "gh")
    #!/usr/bin/env bash
    set -euo pipefail
    python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" merge ${pr_num:+"$pr_num"}
    echo -e "\033[1;32m✅ PR triad merged into main.\033[0m"
    echo -e "\033[1;36m💡 NEXT STEP: Switch to main ('just branch main'), pull merged changes across the triad, then run 'just release <version> <msg>' (tags push in topological order without committing directly to protected main).\033[0m"

# Force merge Pull Request triad bypassing check gates (emergency use only)
[group('vcs: gated')]
pr-merge-force pr_num="": (preflight "gh") (auth-check "gh")
    @python3 "{{_ecosystem_root}}/credence-agent/scripts/manage_pr.py" merge ${pr_num:+"$pr_num"} --force

# Apply GitHub branch protection rules on main branch across triad
[group('vcs: gated')]
branch-protect: (preflight "gh") (auth-check "gh")
    @python3 "{{_ecosystem_root}}/credence-agent/scripts/configure_branch_protection.py"

# Install conventional commit pre-commit hooks across all 3 ecosystem repositories
[group('vcs: gated')]
install-hooks:
    @python3 "{{_ecosystem_root}}/credence-agent/scripts/install_hooks.py"
