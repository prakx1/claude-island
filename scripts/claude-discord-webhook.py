#!/usr/bin/env python3
"""
Claude Code Discord Webhook Notifier

Simple script that sends Claude Code session events to Discord via webhook.
No bot required - just paste your webhook URL.

Usage:
    python3 claude-discord-webhook.py --webhook "https://discord.com/api/webhooks/..."

Or set environment variable:
    export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."
    python3 claude-discord-webhook.py
"""

import argparse
import json
import os
import signal
import socket
import sys
import threading
import urllib.request
import urllib.error
from datetime import datetime
from pathlib import Path

SOCKET_PATH = "/tmp/claude-discord-webhook.sock"

# Colors for Discord embeds
COLORS = {
    "green": 0x57F287,   # Session started, approved
    "red": 0xED4245,     # Session ended, denied
    "blue": 0x5865F2,    # Processing
    "yellow": 0xFEE75C,  # Permission needed
    "orange": 0xE67E22,  # Running tool
    "gray": 0x95A5A6,    # Waiting
    "purple": 0x9B59B6,  # Notification
}


def send_discord_message(webhook_url: str, embeds: list) -> bool:
    """Send a message to Discord via webhook"""
    payload = {
        "username": "Claude Island",
        "embeds": embeds
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        webhook_url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Claude-Island/1.0"
        }
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status in (200, 204)
    except urllib.error.HTTPError as e:
        if e.code == 204:
            return True  # Success with no content
        print(f"Discord error: {e}")
        return False
    except urllib.error.URLError as e:
        print(f"Discord error: {e}")
        return False


def format_tool_input(tool_input: dict, tool_name: str) -> str:
    """Format tool input for display"""
    if not tool_input:
        return "_No input_"

    if tool_name == "Bash":
        cmd = tool_input.get("command", "")
        if len(cmd) > 500:
            cmd = cmd[:500] + "..."
        return f"```bash\n{cmd}\n```"

    elif tool_name == "Write":
        path = tool_input.get("file_path", "unknown")
        content = tool_input.get("content", "")
        preview = content[:200] + "..." if len(content) > 200 else content
        return f"**File:** `{path}`\n```\n{preview}\n```"

    elif tool_name == "Edit":
        path = tool_input.get("file_path", "unknown")
        old = tool_input.get("old_string", "")[:100]
        new = tool_input.get("new_string", "")[:100]
        return f"**File:** `{path}`\n**Replace:** `{old}...`\n**With:** `{new}...`"

    elif tool_name == "Read":
        path = tool_input.get("file_path", "unknown")
        return f"**File:** `{path}`"

    else:
        formatted = json.dumps(tool_input, indent=2)
        if len(formatted) > 500:
            formatted = formatted[:500] + "..."
        return f"```json\n{formatted}\n```"


def create_embed(event: dict) -> dict | None:
    """Create a Discord embed from a hook event"""
    session_id = event.get("session_id", "unknown")[:8]
    cwd = event.get("cwd", "unknown")
    event_type = event.get("event", "")
    status = event.get("status", "")
    tool = event.get("tool", "")
    tool_input = event.get("tool_input", {})

    timestamp = datetime.utcnow().isoformat() + "Z"

    if event_type == "SessionStart":
        return {
            "title": "🟢 Session Started",
            "description": f"**Directory:** `{cwd}`",
            "color": COLORS["green"],
            "footer": {"text": f"Session: {session_id}"},
            "timestamp": timestamp
        }

    elif event_type == "SessionEnd":
        return {
            "title": "🔴 Session Ended",
            "description": f"**Directory:** `{cwd}`",
            "color": COLORS["red"],
            "footer": {"text": f"Session: {session_id}"},
            "timestamp": timestamp
        }

    elif event_type == "UserPromptSubmit":
        return {
            "title": "💬 Processing Prompt",
            "description": "Claude is now working...",
            "color": COLORS["blue"],
            "footer": {"text": f"Session: {session_id} | {cwd}"},
            "timestamp": timestamp
        }

    elif event_type == "PreToolUse" and status != "waiting_for_approval":
        return {
            "title": f"🔧 Running Tool: {tool}",
            "description": format_tool_input(tool_input, tool),
            "color": COLORS["orange"],
            "footer": {"text": f"Session: {session_id}"},
            "timestamp": timestamp
        }

    elif event_type == "PermissionRequest" or status == "waiting_for_approval":
        return {
            "title": "🔐 Permission Required",
            "description": f"**Tool:** `{tool}`\n\n{format_tool_input(tool_input, tool)}",
            "color": COLORS["yellow"],
            "fields": [
                {"name": "Session", "value": f"`{session_id}`", "inline": True},
                {"name": "Directory", "value": f"`{cwd}`", "inline": True}
            ],
            "footer": {"text": "Approve in Claude Island or terminal"},
            "timestamp": timestamp
        }

    elif event_type in ("Stop", "SubagentStop") or status == "waiting_for_input":
        return {
            "title": "⏸️ Waiting for Input",
            "description": "Claude has finished and is waiting for your next prompt.",
            "color": COLORS["gray"],
            "footer": {"text": f"Session: {session_id}"},
            "timestamp": timestamp
        }

    elif event_type == "Notification":
        notification_type = event.get("notification_type", "")
        if notification_type == "permission_prompt":
            return None  # Handled by PermissionRequest
        message = event.get("message", "")
        return {
            "title": f"📢 {notification_type.replace('_', ' ').title()}",
            "description": message[:1000] if message else "_No message_",
            "color": COLORS["purple"],
            "footer": {"text": f"Session: {session_id}"},
            "timestamp": timestamp
        }

    elif event_type == "PreCompact":
        return {
            "title": "📦 Compacting Context",
            "description": "Claude is summarizing the conversation.",
            "color": COLORS["blue"],
            "footer": {"text": f"Session: {session_id}"},
            "timestamp": timestamp
        }

    return None


def handle_client(client_socket: socket.socket, webhook_url: str):
    """Handle incoming hook event"""
    try:
        client_socket.settimeout(1)
        data = b""
        while True:
            try:
                chunk = client_socket.recv(65536)
                if chunk:
                    data += chunk
                else:
                    break
            except socket.timeout:
                break

        if not data:
            return

        event = json.loads(data.decode())
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {event.get('event')} - {event.get('session_id', '')[:8]}")

        embed = create_embed(event)
        if embed:
            send_discord_message(webhook_url, [embed])

    except Exception as e:
        print(f"Error: {e}")
    finally:
        client_socket.close()


def run_server(webhook_url: str):
    """Run the socket server"""
    # Remove existing socket
    try:
        os.unlink(SOCKET_PATH)
    except FileNotFoundError:
        pass

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(SOCKET_PATH)
    os.chmod(SOCKET_PATH, 0o777)
    server.listen(10)
    server.settimeout(1)

    print(f"Listening on {SOCKET_PATH}")
    print("Discord notifications enabled!")
    print("-" * 40)

    while True:
        try:
            client, _ = server.accept()
            thread = threading.Thread(
                target=handle_client,
                args=(client, webhook_url),
                daemon=True
            )
            thread.start()
        except socket.timeout:
            continue
        except Exception as e:
            print(f"Server error: {e}")
            break

    server.close()
    try:
        os.unlink(SOCKET_PATH)
    except:
        pass


def install_hooks():
    """Install Claude Code hooks"""
    claude_dir = Path.home() / ".claude"
    settings_path = claude_dir / "settings.json"

    settings = {}
    if settings_path.exists():
        try:
            settings = json.loads(settings_path.read_text())
        except:
            pass

    hook_script = Path(__file__).resolve()
    python = "python3"
    command = f"{python} {hook_script} --hook"

    hook_entry = [{"type": "command", "command": command}]
    with_matcher = [{"matcher": "*", "hooks": hook_entry}]
    without_matcher = [{"hooks": hook_entry}]

    hooks = settings.get("hooks", {})

    hook_events = [
        ("UserPromptSubmit", without_matcher),
        ("PreToolUse", with_matcher),
        ("PostToolUse", with_matcher),
        ("Notification", with_matcher),
        ("Stop", without_matcher),
        ("SubagentStop", without_matcher),
        ("SessionStart", without_matcher),
        ("SessionEnd", without_matcher),
        ("PreCompact", [{"matcher": "auto", "hooks": hook_entry}, {"matcher": "manual", "hooks": hook_entry}]),
    ]

    for event, config in hook_events:
        if event not in hooks:
            hooks[event] = config
        else:
            has_our_hook = any(
                any("claude-discord-webhook.py" in h.get("command", "") for h in entry.get("hooks", []))
                for entry in hooks[event]
            )
            if not has_our_hook:
                hooks[event].extend(config)

    settings["hooks"] = hooks
    claude_dir.mkdir(exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2))
    print(f"✓ Hooks installed to {settings_path}")


def run_as_hook():
    """Run as a Claude Code hook"""
    try:
        data = json.load(sys.stdin)
    except:
        sys.exit(0)

    event = data.get("hook_event_name", "")

    # Skip permission_prompt notifications
    if event == "Notification" and data.get("notification_type") == "permission_prompt":
        sys.exit(0)

    state = {
        "session_id": data.get("session_id", "unknown"),
        "cwd": data.get("cwd", ""),
        "event": event,
        "tool": data.get("tool_name"),
        "tool_input": data.get("tool_input", {}),
    }

    # Map status
    if event == "UserPromptSubmit":
        state["status"] = "processing"
    elif event == "PreToolUse":
        state["status"] = "running_tool"
    elif event == "PostToolUse":
        state["status"] = "processing"
    elif event == "Stop":
        state["status"] = "waiting_for_input"
    elif event == "SessionStart":
        state["status"] = "starting"
    elif event == "SessionEnd":
        state["status"] = "ended"
    elif event == "Notification":
        state["status"] = "notification"
        state["notification_type"] = data.get("notification_type")
        state["message"] = data.get("message")

    # Send to socket
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(2)
        sock.connect(SOCKET_PATH)
        sock.sendall(json.dumps(state).encode())
        sock.close()
    except:
        pass

    sys.exit(0)


def main():
    parser = argparse.ArgumentParser(description="Claude Code Discord Webhook Notifier")
    parser.add_argument("--webhook", help="Discord webhook URL")
    parser.add_argument("--install", action="store_true", help="Install Claude Code hooks")
    parser.add_argument("--hook", action="store_true", help="Run as hook (internal)")
    parser.add_argument("--test", action="store_true", help="Send test message")
    args = parser.parse_args()

    if args.hook:
        run_as_hook()
        return

    if args.install:
        install_hooks()
        return

    webhook_url = args.webhook or os.environ.get("DISCORD_WEBHOOK_URL")

    if not webhook_url:
        print("ERROR: No webhook URL provided")
        print()
        print("Usage:")
        print('  python3 claude-discord-webhook.py --webhook "https://discord.com/api/webhooks/..."')
        print()
        print("Or set environment variable:")
        print('  export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."')
        sys.exit(1)

    if args.test:
        print("Sending test message...")
        success = send_discord_message(webhook_url, [{
            "title": "🟢 Claude Island Connected",
            "description": "Discord notifications are working!",
            "color": COLORS["green"],
            "timestamp": datetime.utcnow().isoformat() + "Z"
        }])
        print("✓ Success!" if success else "✗ Failed")
        return

    print("=" * 40)
    print("Claude Code Discord Notifier")
    print("=" * 40)
    print()

    # Install hooks if not already
    install_hooks()
    print()

    # Handle shutdown
    def shutdown(sig, frame):
        print("\nShutting down...")
        try:
            os.unlink(SOCKET_PATH)
        except:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    run_server(webhook_url)


if __name__ == "__main__":
    main()
