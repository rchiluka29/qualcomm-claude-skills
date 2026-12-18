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
    echo ""
    echo " You need a GitHub Personal Access Token (PAT)."
    echo " This is NOT your GitHub password — it is a token"
    echo " you generate once on GitHub and paste here."
    echo ""
    echo " Steps:"
    echo "   1. Open: https://github.com/settings/tokens/new"
    echo "      (or: GitHub → Settings → Developer settings"
    echo "            → Personal access tokens → Tokens (classic) → Generate new)"
    echo "   2. Give it any name, e.g. 'qualcomm-claude-skills'"
    echo "   3. Expiry: set to your preference (90 days or No expiration)"
    echo "   4. Tick these checkboxes ONLY:"
    echo "        [x] repo  →  then tick ONLY: repo:status, public_repo"
    echo "            (do NOT tick the full 'repo' scope — read-only is enough)"
    echo "        [x] read:user"
    echo "   5. Click 'Generate token'"
    echo "   6. Copy the token that starts with  ghp_..."
    echo ""
    echo " The token is stored locally in: $TOKEN_FILE"
    echo " It is never committed to git or logged anywhere."
    echo "──────────────────────────────────────────"
    echo -n "Paste your GitHub token (or press Enter to skip): "
    read -r GH_TOKEN
    if [ -n "$GH_TOKEN" ]; then
        # Basic sanity check: GitHub tokens start with ghp_ or github_pat_
        if echo "$GH_TOKEN" | grep -qE '^(ghp_|github_pat_)'; then
            echo "$GH_TOKEN" > "$TOKEN_FILE"
            chmod 600 "$TOKEN_FILE"
            echo "  ✓ GitHub token saved to $TOKEN_FILE"
        else
            echo "  ⚠ That doesn't look like a GitHub token (should start with ghp_)"
            echo "    Saving anyway — if GitHub calls fail, regenerate at:"
            echo "    https://github.com/settings/tokens"
            echo "$GH_TOKEN" > "$TOKEN_FILE"
            chmod 600 "$TOKEN_FILE"
        fi
    else
        echo "  ⚠ Skipped — GitHub features disabled until you save a token:"
        echo "    echo 'ghp_...' > $TOKEN_FILE && chmod 600 $TOKEN_FILE"
    fi
fi
echo ""

# ── 5. Kerberos keytab (auto-kinit, stored once) ─────────────────────────────
# Your corp username is the short login ID Qualcomm IT assigned you —
# the part before @ in your email, e.g. rchiluka (not rchiluka@qti.qualcomm.com).
# It is the same username you use to log into your Linux machine and VPN.
KEYTAB_FILE="$CONFIG_DIR/krb5.keytab"
KINIT="/opt/quest/bin/kinit"
KTUTIL="/opt/quest/bin/ktutil"

if [ -f "$KEYTAB_FILE" ]; then
    echo "Kerberos keytab : already exists  ✓"
    # Verify it still works
    if "$KINIT" -k -t "$KEYTAB_FILE" &>/dev/null 2>&1; then
        echo "  (verified — auto-kinit is active)"
    else
        echo "  ⚠ Keytab exists but test kinit failed — your password may have changed."
        echo "    Delete it and re-run install.sh to recreate:"
        echo "    rm $KEYTAB_FILE && ./install.sh"
    fi
else
    echo "──────────────────────────────────────────"
    echo " Kerberos keytab setup (one-time)"
    echo ""
    echo " Your corp username is the short login ID Qualcomm IT gave you."
    echo " It is the part BEFORE the @ in your Qualcomm email."
    echo " Example: if your email is rchiluka@qti.qualcomm.com"
    echo "          your corp username is: rchiluka"
    echo " It is the same username you use to SSH into this machine."
    echo ""
    echo " Your Kerberos (corp) password is the SAME password you use"
    echo " for VPN, corp Wi-Fi, and SSH login — NOT your GitHub password."
    echo "──────────────────────────────────────────"

    # Try auto-detect username from an existing ticket
    CORP_USER=""
    KLIST="/opt/quest/bin/klist"
    if [ -x "$KLIST" ] && "$KLIST" -s &>/dev/null 2>&1; then
        CORP_USER=$("$KLIST" 2>/dev/null | grep -Eo '[a-z][a-z0-9_.-]+@[A-Z.]+' | head -1 | cut -d@ -f1)
    fi

    if [ -n "$CORP_USER" ]; then
        echo "  Detected corp username from Kerberos: $CORP_USER"
        echo -n "  Is this correct? (press Enter to confirm, or type a different username): "
        read -r INPUT
        [ -n "$INPUT" ] && CORP_USER="$INPUT"
    else
        echo -n "  Enter your corp username (e.g. rchiluka): "
        read -r CORP_USER
    fi

    if [ -z "$CORP_USER" ]; then
        echo "  ⚠ Skipped — Orbit CR will require manual  kinit  before each use"
    elif [ ! -x "$KTUTIL" ]; then
        echo "  ⚠ ktutil not found at $KTUTIL — cannot create keytab"
        echo "    Orbit CR will require manual kinit before each use"
    else
        REALM="AP.QUALCOMM.COM"
        PRINCIPAL="${CORP_USER}@${REALM}"
        KEYTAB_TMP="${KEYTAB_FILE}.tmp"
        echo ""
        echo "  Creating keytab for $PRINCIPAL"
        echo "  Enter your Kerberos/corp password when prompted."
        echo "  (This is the same password you use for VPN and SSH)"
        echo ""

        # Read password securely — never passed as a visible process argument
        echo -n "  Kerberos password: "
        read -rs KRB_PASS
        echo ""

        if [ -z "$KRB_PASS" ]; then
            echo "  ⚠ No password entered — skipping keytab setup"
        else
            # Quest/Heimdal ktutil: -k <file> add -p <principal> -V <kvno> -e <enctype> -w <password>
            # -V 1 must be explicit — without it ktutil prompts interactively for key version
            if "$KTUTIL" -k "$KEYTAB_TMP" add \
                    -p "$PRINCIPAL" -V 1 \
                    -e aes256-cts-hmac-sha1-96 \
                    -w "$KRB_PASS" 2>/dev/null; then
                # Also add aes128 for broader compatibility
                "$KTUTIL" -k "$KEYTAB_TMP" add \
                    -p "$PRINCIPAL" -V 1 \
                    -e aes128-cts-hmac-sha1-96 \
                    -w "$KRB_PASS" 2>/dev/null || true
                unset KRB_PASS   # clear from memory immediately

                mv "$KEYTAB_TMP" "$KEYTAB_FILE"
                chmod 600 "$KEYTAB_FILE"

                # Verify the keytab actually works
                if "$KINIT" -k -t "$KEYTAB_FILE" "$PRINCIPAL" &>/dev/null 2>&1; then
                    echo "  ✓ Keytab created and verified — Kerberos will auto-refresh"
                else
                    echo "  ✗ Keytab created but kinit test failed."
                    echo "    Your password may be wrong, or the account may need VPN."
                    echo "    Delete and retry: rm $KEYTAB_FILE && ./install.sh"
                    rm -f "$KEYTAB_FILE"
                fi
            else
                unset KRB_PASS
                rm -f "$KEYTAB_TMP"
                echo "  ✗ ktutil failed — keytab not created"
                echo "    Orbit CR will require manual kinit before each use"
            fi
        fi
    fi
fi
echo ""

# ── 6. Export UCRA_CONFIG_DIR so Python finds the right config dir ────────────
SHELL_RC=""
for rc in \
    "/local/mnt/workspace/$USER/.bashrc" \
    "/local/mnt/workspace/$USER/.bash_profile" \
    "$HOME/.bashrc" \
    "$HOME/.bash_profile" \
    "$HOME/.profile"
do
    if [ -f "$rc" ]; then SHELL_RC="$rc"; break; fi
done

EXPORT_LINE="export UCRA_CONFIG_DIR=\"$CONFIG_DIR\""
if [ -n "$SHELL_RC" ] && ! grep -qF "UCRA_CONFIG_DIR" "$SHELL_RC" 2>/dev/null; then
    echo "" >> "$SHELL_RC"
    echo "# Added by qualcomm-claude-skills install.sh" >> "$SHELL_RC"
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
