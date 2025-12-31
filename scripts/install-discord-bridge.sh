#!/bin/bash
#
# Claude Discord Bridge - Installation Script
#
# This script installs the Discord bridge for Claude Code.
#

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BRIDGE_SCRIPT="$SCRIPT_DIR/claude-discord-bridge.py"

echo "========================================"
echo "Claude Discord Bridge - Installation"
echo "========================================"
echo

# Check for Python
if command -v python3 &> /dev/null; then
    PYTHON=python3
elif command -v python &> /dev/null; then
    PYTHON=python
else
    echo "ERROR: Python not found. Please install Python 3."
    exit 1
fi

echo "Using Python: $PYTHON"

# Install dependencies
echo
echo "Installing Python dependencies..."
$PYTHON -m pip install -r "$SCRIPT_DIR/requirements-discord.txt" --quiet

# Check for environment variables
echo
echo "Checking configuration..."

if [ -z "$DISCORD_BOT_TOKEN" ]; then
    echo
    echo "DISCORD_BOT_TOKEN is not set!"
    echo
    echo "To create a Discord bot:"
    echo "1. Go to https://discord.com/developers/applications"
    echo "2. Click 'New Application' and give it a name"
    echo "3. Go to 'Bot' in the sidebar"
    echo "4. Click 'Reset Token' and copy the token"
    echo "5. Enable 'Message Content Intent' under Privileged Gateway Intents"
    echo
    read -p "Enter your Discord Bot Token: " DISCORD_BOT_TOKEN
    echo
fi

if [ -z "$DISCORD_CHANNEL_ID" ]; then
    echo
    echo "DISCORD_CHANNEL_ID is not set!"
    echo
    echo "To get your channel ID:"
    echo "1. Enable Developer Mode in Discord (Settings > App Settings > Advanced)"
    echo "2. Right-click the channel you want notifications in"
    echo "3. Click 'Copy Channel ID'"
    echo
    read -p "Enter your Discord Channel ID: " DISCORD_CHANNEL_ID
    echo
fi

# Save to shell config
SHELL_CONFIG=""
if [ -f "$HOME/.zshrc" ]; then
    SHELL_CONFIG="$HOME/.zshrc"
elif [ -f "$HOME/.bashrc" ]; then
    SHELL_CONFIG="$HOME/.bashrc"
fi

if [ -n "$SHELL_CONFIG" ]; then
    echo
    read -p "Save configuration to $SHELL_CONFIG? (y/n) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        # Remove old entries
        sed -i.bak '/DISCORD_BOT_TOKEN/d' "$SHELL_CONFIG" 2>/dev/null || true
        sed -i.bak '/DISCORD_CHANNEL_ID/d' "$SHELL_CONFIG" 2>/dev/null || true

        # Add new entries
        echo "" >> "$SHELL_CONFIG"
        echo "# Claude Discord Bridge" >> "$SHELL_CONFIG"
        echo "export DISCORD_BOT_TOKEN=\"$DISCORD_BOT_TOKEN\"" >> "$SHELL_CONFIG"
        echo "export DISCORD_CHANNEL_ID=\"$DISCORD_CHANNEL_ID\"" >> "$SHELL_CONFIG"

        echo "Configuration saved to $SHELL_CONFIG"
    fi
fi

# Export for current session
export DISCORD_BOT_TOKEN
export DISCORD_CHANNEL_ID

# Install hooks
echo
echo "Installing Claude Code hooks..."
$PYTHON "$BRIDGE_SCRIPT" --install

# Create invite URL
echo
echo "========================================"
echo "Discord Bot Invite URL"
echo "========================================"
echo
echo "Invite your bot to your server using this URL:"
echo "(Replace YOUR_CLIENT_ID with your application's Client ID from the Developer Portal)"
echo
echo "https://discord.com/api/oauth2/authorize?client_id=YOUR_CLIENT_ID&permissions=2048&scope=bot"
echo
echo "Required permissions: Send Messages"
echo

# Instructions
echo
echo "========================================"
echo "Installation Complete!"
echo "========================================"
echo
echo "To start the bridge:"
echo "  $PYTHON $BRIDGE_SCRIPT"
echo
echo "Or run in background:"
echo "  nohup $PYTHON $BRIDGE_SCRIPT > /tmp/claude-discord-bridge.log 2>&1 &"
echo
echo "Commands available in Discord:"
echo "  !status      - Show active Claude sessions"
echo "  !help_claude - Show help message"
echo
