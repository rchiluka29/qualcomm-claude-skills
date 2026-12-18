#!/usr/bin/env bash
# install.sh — Install Qualcomm Claude Skills into the right .claude/skills/ dir.
# Run once per machine. Safe to re-run (idempotent — symlinks are overwritten).
#
# Override the target directory:
#   CLAUDE_SKILLS_DIR=/path/to/.claude/skills ./install.sh

set -e

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_SRC="$REPO_DIR/skills"

# ── Find where Claude Code stores its skills ──────────────────────────────────
# On Qualcomm machines HOME is often on a quota-limited NFS mount (/usr2/...)
# while actual work happens on /local/mnt/workspace/<user>/. Claude Code uses
# whatever directory its config resolves to — detect it in priority order.
_find_claude_dir() {
    # 1. Explicit override from env
    if [ -n "$CLAUDE_SKILLS_DIR" ]; then
        echo "$CLAUDE_SKILLS_DIR"
        return
    fi
    # 2. Already-existing .claude dir under common Qualcomm workspace paths
    for base in \
        "/local/mnt/workspace/$USER" \
        "/local/mnt/workspace2/$USER" \
        "/scratch/$USER" \
        "$HOME"
    do
        if [ -d "$base/.claude" ]; then
            echo "$base/.claude/skills"
            return
        fi
    done
    # 3. Fallback: $HOME (standard)
    echo "$HOME/.claude/skills"
}

SKILLS_DIR="$(_find_claude_dir)"

echo "Installing Qualcomm Claude Skills..."
echo "  Source : $SKILLS_SRC"
echo "  Target : $SKILLS_DIR"
echo ""

# Create the target dir — if this fails, guide the user
if ! mkdir -p "$SKILLS_DIR" 2>/dev/null; then
    echo "ERROR: cannot create $SKILLS_DIR"
    echo ""
    echo "Your HOME ($HOME) may be on a quota-limited mount."
    echo "Set the target explicitly and retry:"
    echo ""
    echo "  CLAUDE_SKILLS_DIR=/local/mnt/workspace/$USER/.claude/skills ./install.sh"
    exit 1
fi

# Install each skill as a symlink
for skill_path in "$SKILLS_SRC"/*/; do
    skill_name="$(basename "$skill_path")"
    target="$SKILLS_DIR/$skill_name"
    ln -sfn "$skill_path" "$target"
    echo "  ✓ $skill_name"
done

# Install Python deps (non-interactive, quiet)
UCRA_REQ="$SKILLS_SRC/unified-code-review-access/requirements.txt"
if [ -f "$UCRA_REQ" ]; then
    echo ""
    echo "Installing Python dependencies..."
    pip3 install -q -r "$UCRA_REQ"
    echo "  ✓ dependencies installed"
fi

echo ""
echo "Done. Restart Claude Code (or open a new session) and the skills will appear."
echo ""
echo "Quick test:"
echo "  python3 $SKILLS_SRC/my-reviews/scripts/query.py --detect-only"
