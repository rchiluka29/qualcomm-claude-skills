#!/usr/bin/env bash
# install.sh — Install Qualcomm Claude Skills.
# Run once per machine. Safe to re-run (idempotent).
#
# Override the skills target directory:
#   CLAUDE_SKILLS_DIR=/path/to/.claude/skills ./install.sh

set -e

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SKILLS_SRC="$REPO_DIR/skills"
PACKAGES_DIR="$REPO_DIR/.packages"

# ── Find where Claude Code stores its skills ──────────────────────────────────
_find_claude_dir() {
    if [ -n "$CLAUDE_SKILLS_DIR" ]; then
        echo "$CLAUDE_SKILLS_DIR"; return
    fi
    for base in \
        "/local/mnt/workspace/$USER" \
        "/local/mnt/workspace2/$USER" \
        "/scratch/$USER" \
        "$HOME"
    do
        if [ -d "$base/.claude" ]; then
            echo "$base/.claude/skills"; return
        fi
    done
    echo "$HOME/.claude/skills"
}

# ── Find writable config dir (avoids quota-limited /usr2 HOME) ───────────────
_find_config_dir() {
    for base in \
        "/local/mnt/workspace/$USER" \
        "/local/mnt/workspace2/$USER" \
        "/scratch/$USER"
    do
        if [ -d "$base" ]; then
            echo "$base/.config/ucra"; return
        fi
    done
    echo "$HOME/.config/ucra"
}

SKILLS_DIR="$(_find_claude_dir)"
CONFIG_DIR="$(_find_config_dir)"

echo "========================================"
echo " Qualcomm Claude Skills — Install"
echo "========================================"
echo "  Repo    : $REPO_DIR"
echo "  Skills  : $SKILLS_DIR"
echo "  Config  : $CONFIG_DIR"
echo "  Packages: $PACKAGES_DIR"
echo ""

# ── 1. Create dirs ────────────────────────────────────────────────────────────
if ! mkdir -p "$SKILLS_DIR" 2>/dev/null; then
    echo "ERROR: cannot create $SKILLS_DIR"
    echo "Try: CLAUDE_SKILLS_DIR=/local/mnt/workspace/$USER/.claude/skills ./install.sh"
    exit 1
fi
mkdir -p "$CONFIG_DIR"
chmod 700 "$CONFIG_DIR"

# ── 2. Symlink skills ─────────────────────────────────────────────────────────
echo "Installing skills..."
for skill_path in "$SKILLS_SRC"/*/; do
    skill_name="$(basename "$skill_path")"
    ln -sfn "$skill_path" "$SKILLS_DIR/$skill_name"
    echo "  ✓ $skill_name"
done
echo ""

# ── 3. Python dependencies → repo/.packages/ (never writes to HOME) ──────────
UCRA_REQ="$SKILLS_SRC/unified-code-review-access/requirements.txt"
if [ -f "$UCRA_REQ" ]; then
    echo "Installing Python dependencies..."
    mkdir -p "$PACKAGES_DIR"
    pip3 install -q --target "$PACKAGES_DIR" -r "$UCRA_REQ"
    echo "  ✓ dependencies installed"
    echo ""
fi

# ── 4. GitHub token (stored once, never asked again) ─────────────────────────
TOKEN_FILE="$CONFIG_DIR/github_token"
if [ -f "$TOKEN_FILE" ] && [ -s "$TOKEN_FILE" ]; then
    echo "GitHub token : already saved  ✓"
else
    echo "──────────────────────────────────────────"
    echo " GitHub token setup (one-time)"
    echo " Create a read-only PAT at:"
    echo "   https://github.com/settings/tokens"
    echo " Scopes needed: repo (read), read:user"
    echo "──────────────────────────────────────────"
    echo -n "Paste your GitHub token (or press Enter to skip): "
    read -r GH_TOKEN
    if [ -n "$GH_TOKEN" ]; then
        echo "$GH_TOKEN" > "$TOKEN_FILE"
        chmod 600 "$TOKEN_FILE"
        echo "  ✓ GitHub token saved to $TOKEN_FILE"
    else
        echo "  ⚠ Skipped — GitHub features will be disabled until you run:"
        echo "    echo 'ghp_...' > $TOKEN_FILE && chmod 600 $TOKEN_FILE"
    fi
fi
echo ""

# ── 5. Kerberos keytab (auto-kinit, stored once) ─────────────────────────────
KEYTAB_FILE="$CONFIG_DIR/krb5.keytab"
if [ -f "$KEYTAB_FILE" ]; then
    echo "Kerberos keytab : already exists  ✓"
else
    echo "──────────────────────────────────────────"
    echo " Kerberos keytab setup (one-time)"
    echo " This lets skills auto-refresh your Kerberos"
    echo " ticket so you never need to run kinit manually."
    echo "──────────────────────────────────────────"

    # Find corp username from Kerberos or prompt
    CORP_USER=""
    if command -v klist &>/dev/null && klist -s &>/dev/null 2>&1; then
        CORP_USER=$(klist 2>/dev/null | grep -Eo '[a-z][a-z0-9_-]+@[A-Z.]+' | head -1 | cut -d@ -f1)
    fi
    if [ -z "$CORP_USER" ]; then
        echo -n "Enter your corp username (e.g. rchiluka): "
        read -r CORP_USER
    fi

    if [ -z "$CORP_USER" ]; then
        echo "  ⚠ Skipped — Orbit CR features will require manual kinit"
    else
        REALM="AP.QUALCOMM.COM"
        PRINCIPAL="${CORP_USER}@${REALM}"
        KTUTIL=$(command -v ktutil 2>/dev/null || echo "/opt/quest/bin/ktutil")

        if [ ! -x "$KTUTIL" ]; then
            echo "  ⚠ ktutil not found — cannot create keytab automatically"
            echo "    Orbit CR will require manual kinit before each use"
        else
            echo "Creating keytab for $PRINCIPAL"
            echo "You will be prompted for your Kerberos (corp) password once."
            echo ""
            KEYTAB_TMP="${KEYTAB_FILE}.tmp"
            # Drive ktutil interactively
            {
                echo "addent -password -p ${PRINCIPAL} -k 1 -e aes256-cts-hmac-sha1-96"
                # password will be prompted by ktutil from /dev/tty
                echo "wkt ${KEYTAB_TMP}"
                echo "quit"
            } | "$KTUTIL" 2>&1

            if [ -f "$KEYTAB_TMP" ]; then
                mv "$KEYTAB_TMP" "$KEYTAB_FILE"
                chmod 600 "$KEYTAB_FILE"
                # Verify
                KINIT=$(command -v kinit 2>/dev/null || echo "/opt/quest/bin/kinit")
                if "$KINIT" -k -t "$KEYTAB_FILE" "$PRINCIPAL" &>/dev/null 2>&1; then
                    echo "  ✓ Keytab created and verified — Kerberos refreshes automatically"
                else
                    echo "  ✗ Keytab created but test kinit failed"
                    echo "    Check password and try: kinit -k -t $KEYTAB_FILE $PRINCIPAL"
                fi
            else
                echo "  ✗ Keytab creation failed — Orbit CR will require manual kinit"
            fi
        fi
    fi
fi
echo ""

# ── 6. Export UCRA_CONFIG_DIR so Python finds the right config dir ────────────
SHELL_RC=""
for rc in "$HOME/.bashrc" "$HOME/.bash_profile" "$HOME/.profile"; do
    if [ -f "$rc" ]; then SHELL_RC="$rc"; break; fi
done

EXPORT_LINE="export UCRA_CONFIG_DIR=\"$CONFIG_DIR\""
if [ -n "$SHELL_RC" ] && ! grep -qF "UCRA_CONFIG_DIR" "$SHELL_RC"; then
    echo "$EXPORT_LINE" >> "$SHELL_RC"
    echo "Added UCRA_CONFIG_DIR to $SHELL_RC  ✓"
fi
export UCRA_CONFIG_DIR="$CONFIG_DIR"

# ── Done ──────────────────────────────────────────────────────────────────────
echo "========================================"
echo " Installation complete!"
echo " Restart Claude Code to activate skills."
echo ""
echo " Quick test:"
echo "   python3 $SKILLS_SRC/my-reviews/scripts/query.py --detect-only"
echo "========================================"
