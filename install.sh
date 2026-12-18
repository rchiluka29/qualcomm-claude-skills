#!/usr/bin/env bash
# install.sh — Install Qualcomm Claude Skills into ~/.claude/skills/
# Run once per machine. Safe to re-run (idempotent — symlinks are overwritten).

set -e

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_DIR="$HOME/.claude/skills"
SKILLS_SRC="$REPO_DIR/skills"

echo "Installing Qualcomm Claude Skills..."
echo "  Source : $SKILLS_SRC"
echo "  Target : $SKILLS_DIR"
echo ""

mkdir -p "$SKILLS_DIR"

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
