#!/usr/bin/env python3
"""
Claude Code Discord Bridge

A standalone bridge that connects Claude Code sessions to Discord.
- Receives hook events via Unix socket
- Posts notifications to Discord
- Handles permission approvals via Discord buttons

Usage:
    export DISCORD_BOT_TOKEN="your-bot-token"
    export DISCORD_CHANNEL_ID="your-channel-id"
    python claude-discord-bridge.py

Optional:
    export DISCORD_USER_ID="your-user-id"  # Only accept commands from this user
"""

import asyncio
import json
import os
import signal
import socket
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

try:
    import discord
    from discord import ui
    from discord.ext import commands
except ImportError:
    print("ERROR: discord.py not installed. Run: pip install discord.py")
    sys.exit(1)

# Configuration
SOCKET_PATH = "/tmp/claude-discord-bridge.sock"
DISCORD_BOT_TOKEN = os.environ.get("DISCORD_BOT_TOKEN")
DISCORD_CHANNEL_ID = os.environ.get("DISCORD_CHANNEL_ID")
DISCORD_USER_ID = os.environ.get("DISCORD_USER_ID")  # Optional: restrict to one user

# Validate configuration
if not DISCORD_BOT_TOKEN:
    print("ERROR: DISCORD_BOT_TOKEN environment variable not set")
    print("Get your bot token from: https://discord.com/developers/applications")
    sys.exit(1)

if not DISCORD_CHANNEL_ID:
    print("ERROR: DISCORD_CHANNEL_ID environment variable not set")
    print("Right-click your Discord channel and select 'Copy Channel ID'")
    sys.exit(1)

# Track pending permissions: tool_use_id -> (client_socket, event_data, asyncio.Future)
pending_permissions: dict = {}
pending_lock = threading.Lock()

# Track active sessions for status display
active_sessions: dict = {}

# Discord bot setup
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix="!", intents=intents)

# Reference to the notification channel
notification_channel: Optional[discord.TextChannel] = None


class PermissionView(ui.View):
    """Discord UI with Approve/Deny buttons for permission requests"""

    def __init__(self, tool_use_id: str, session_id: str):
        super().__init__(timeout=300)  # 5 minute timeout
        self.tool_use_id = tool_use_id
        self.session_id = session_id
        self.decided = False

    async def on_timeout(self):
        if not self.decided:
            await self.handle_decision("deny", "Timed out (5 minutes)")

    async def handle_decision(self, decision: str, reason: Optional[str] = None):
        if self.decided:
            return
        self.decided = True

        with pending_lock:
            if self.tool_use_id in pending_permissions:
                client_socket, event_data, future = pending_permissions.pop(self.tool_use_id)

                # Send response to the hook script
                response = {"decision": decision}
                if reason:
                    response["reason"] = reason

                try:
                    client_socket.sendall(json.dumps(response).encode())
                except Exception as e:
                    print(f"Error sending response: {e}")
                finally:
                    try:
                        client_socket.close()
                    except:
                        pass

        # Disable buttons
        for item in self.children:
            item.disabled = True

    @ui.button(label="Approve", style=discord.ButtonStyle.success, emoji="✅")
    async def approve_button(self, interaction: discord.Interaction, button: ui.Button):
        # Check if user is authorized (if DISCORD_USER_ID is set)
        if DISCORD_USER_ID and str(interaction.user.id) != DISCORD_USER_ID:
            await interaction.response.send_message(
                "You are not authorized to approve this request.", ephemeral=True
            )
            return

        await self.handle_decision("allow")
        await interaction.response.edit_message(
            content=f"✅ **Approved** by {interaction.user.display_name}",
            view=self
        )

    @ui.button(label="Deny", style=discord.ButtonStyle.danger, emoji="❌")
    async def deny_button(self, interaction: discord.Interaction, button: ui.Button):
        if DISCORD_USER_ID and str(interaction.user.id) != DISCORD_USER_ID:
            await interaction.response.send_message(
                "You are not authorized to deny this request.", ephemeral=True
            )
            return

        await self.handle_decision("deny", "Denied via Discord")
        await interaction.response.edit_message(
            content=f"❌ **Denied** by {interaction.user.display_name}",
            view=self
        )


def format_tool_input(tool_input: dict, tool_name: str) -> str:
    """Format tool input for display in Discord"""
    if not tool_input:
        return "_No input_"

    # Special formatting for common tools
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
        # Generic formatting
        formatted = json.dumps(tool_input, indent=2)
        if len(formatted) > 500:
            formatted = formatted[:500] + "..."
        return f"```json\n{formatted}\n```"


async def send_notification(event: dict):
    """Send a notification to Discord based on the event type"""
    global notification_channel

    if not notification_channel:
        return

    session_id = event.get("session_id", "unknown")[:8]
    cwd = event.get("cwd", "unknown")
    event_type = event.get("event", "")
    status = event.get("status", "")
    tool = event.get("tool", "")
    tool_input = event.get("tool_input", {})
    tool_use_id = event.get("tool_use_id", "")

    # Update session tracking
    active_sessions[session_id] = {
        "cwd": cwd,
        "status": status,
        "last_update": datetime.now().isoformat()
    }

    # Format message based on event type
    if event_type == "SessionStart":
        embed = discord.Embed(
            title="🟢 Session Started",
            description=f"**Directory:** `{cwd}`",
            color=discord.Color.green(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id}")
        await notification_channel.send(embed=embed)

    elif event_type == "SessionEnd":
        embed = discord.Embed(
            title="🔴 Session Ended",
            description=f"**Directory:** `{cwd}`",
            color=discord.Color.red(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id}")
        await notification_channel.send(embed=embed)

        # Remove from active sessions
        active_sessions.pop(session_id, None)

    elif event_type == "UserPromptSubmit":
        embed = discord.Embed(
            title="💬 Processing Prompt",
            description="Claude is now working...",
            color=discord.Color.blue(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id} | {cwd}")
        await notification_channel.send(embed=embed)

    elif event_type == "PreToolUse" and status != "waiting_for_approval":
        # Only show for non-permission tools (permission ones get special handling)
        embed = discord.Embed(
            title=f"🔧 Running Tool: {tool}",
            description=format_tool_input(tool_input, tool),
            color=discord.Color.orange(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id}")
        await notification_channel.send(embed=embed)

    elif event_type == "PermissionRequest" or status == "waiting_for_approval":
        # This is the important one - needs buttons!
        embed = discord.Embed(
            title="🔐 Permission Required",
            description=f"**Tool:** `{tool}`\n\n{format_tool_input(tool_input, tool)}",
            color=discord.Color.gold(),
            timestamp=datetime.now()
        )
        embed.add_field(name="Session", value=f"`{session_id}`", inline=True)
        embed.add_field(name="Directory", value=f"`{cwd}`", inline=True)
        embed.set_footer(text="Click Approve or Deny below")

        view = PermissionView(tool_use_id=tool_use_id, session_id=session_id)
        await notification_channel.send(embed=embed, view=view)

    elif event_type == "Stop" or status == "waiting_for_input":
        embed = discord.Embed(
            title="⏸️ Waiting for Input",
            description="Claude has finished and is waiting for your next prompt.",
            color=discord.Color.greyple(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id}")
        await notification_channel.send(embed=embed)

    elif event_type == "Notification":
        notification_type = event.get("notification_type", "")
        message = event.get("message", "")

        if notification_type == "permission_prompt":
            # Skip - handled by PermissionRequest
            return

        embed = discord.Embed(
            title=f"📢 {notification_type.replace('_', ' ').title()}",
            description=message[:1000] if message else "_No message_",
            color=discord.Color.purple(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id}")
        await notification_channel.send(embed=embed)

    elif event_type == "PreCompact":
        embed = discord.Embed(
            title="📦 Compacting Context",
            description="Claude is summarizing the conversation to save context space.",
            color=discord.Color.dark_blue(),
            timestamp=datetime.now()
        )
        embed.set_footer(text=f"Session: {session_id}")
        await notification_channel.send(embed=embed)


def handle_client(client_socket: socket.socket, event_loop: asyncio.AbstractEventLoop):
    """Handle a client connection from the hook script"""
    try:
        # Set socket to non-blocking with timeout
        client_socket.settimeout(0.5)

        # Read data
        data = b""
        start_time = datetime.now()
        while (datetime.now() - start_time).total_seconds() < 1:
            try:
                chunk = client_socket.recv(131072)
                if chunk:
                    data += chunk
                else:
                    break
            except socket.timeout:
                if data:
                    break
                continue

        if not data:
            client_socket.close()
            return

        # Parse event
        try:
            event = json.loads(data.decode())
        except json.JSONDecodeError:
            print(f"Failed to parse event: {data[:100]}")
            client_socket.close()
            return

        print(f"Received: {event.get('event')} for session {event.get('session_id', '')[:8]}")

        # Check if this is a permission request that needs a response
        if event.get("status") == "waiting_for_approval":
            tool_use_id = event.get("tool_use_id", f"unknown-{datetime.now().timestamp()}")

            with pending_lock:
                pending_permissions[tool_use_id] = (client_socket, event, None)

            # Send notification to Discord (async)
            asyncio.run_coroutine_threadsafe(send_notification(event), event_loop)

            # Don't close the socket - wait for user response via Discord
            # The socket will be closed when the user clicks Approve/Deny
            return

        # For non-permission events, send notification and close
        asyncio.run_coroutine_threadsafe(send_notification(event), event_loop)
        client_socket.close()

    except Exception as e:
        print(f"Error handling client: {e}")
        try:
            client_socket.close()
        except:
            pass


def run_socket_server(event_loop: asyncio.AbstractEventLoop):
    """Run the Unix socket server in a separate thread"""
    # Remove existing socket
    try:
        os.unlink(SOCKET_PATH)
    except FileNotFoundError:
        pass

    # Create socket
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(SOCKET_PATH)
    os.chmod(SOCKET_PATH, 0o777)
    server.listen(10)
    server.settimeout(1)  # Allow periodic checking for shutdown

    print(f"Socket server listening on {SOCKET_PATH}")

    while True:
        try:
            client, _ = server.accept()
            # Handle each client in a thread
            thread = threading.Thread(
                target=handle_client,
                args=(client, event_loop),
                daemon=True
            )
            thread.start()
        except socket.timeout:
            continue
        except Exception as e:
            print(f"Socket server error: {e}")
            break

    server.close()
    try:
        os.unlink(SOCKET_PATH)
    except:
        pass


@bot.event
async def on_ready():
    """Called when Discord bot is ready"""
    global notification_channel

    print(f"Discord bot logged in as {bot.user}")

    # Get the notification channel
    try:
        channel_id = int(DISCORD_CHANNEL_ID)
        notification_channel = bot.get_channel(channel_id)
        if not notification_channel:
            notification_channel = await bot.fetch_channel(channel_id)
        print(f"Posting to channel: #{notification_channel.name}")
    except Exception as e:
        print(f"ERROR: Could not find channel {DISCORD_CHANNEL_ID}: {e}")
        return

    # Send startup message
    embed = discord.Embed(
        title="🤖 Claude Discord Bridge Online",
        description="Monitoring Claude Code sessions.\nI'll notify you when Claude needs permission to run tools.",
        color=discord.Color.green(),
        timestamp=datetime.now()
    )
    await notification_channel.send(embed=embed)

    # Start socket server in background thread
    loop = asyncio.get_event_loop()
    socket_thread = threading.Thread(
        target=run_socket_server,
        args=(loop,),
        daemon=True
    )
    socket_thread.start()


@bot.command(name="status")
async def status_command(ctx):
    """Show active Claude sessions"""
    if not active_sessions:
        await ctx.send("No active Claude sessions.")
        return

    embed = discord.Embed(
        title="📊 Active Sessions",
        color=discord.Color.blue(),
        timestamp=datetime.now()
    )

    for session_id, info in active_sessions.items():
        embed.add_field(
            name=f"Session: {session_id}",
            value=f"**Status:** {info['status']}\n**Directory:** `{info['cwd']}`",
            inline=False
        )

    await ctx.send(embed=embed)


@bot.command(name="help_claude")
async def help_command(ctx):
    """Show help message"""
    embed = discord.Embed(
        title="🤖 Claude Discord Bridge Help",
        color=discord.Color.blue()
    )
    embed.add_field(
        name="Commands",
        value="""
`!status` - Show active Claude sessions
`!help_claude` - Show this help message
        """,
        inline=False
    )
    embed.add_field(
        name="Permission Requests",
        value="When Claude needs to run a tool that requires approval, I'll post a message with **Approve** and **Deny** buttons. Click the appropriate button to respond.",
        inline=False
    )
    await ctx.send(embed=embed)


def install_hooks():
    """Install Claude Code hooks to point to this bridge"""
    claude_dir = Path.home() / ".claude"
    settings_path = claude_dir / "settings.json"

    # Load existing settings
    settings = {}
    if settings_path.exists():
        try:
            settings = json.loads(settings_path.read_text())
        except json.JSONDecodeError:
            pass

    # Create hook script path
    hook_script = Path(__file__).resolve()

    # Detect python
    python = "python3" if os.system("which python3 > /dev/null 2>&1") == 0 else "python"
    command = f"{python} {hook_script} --hook"

    hook_entry = [{"type": "command", "command": command}]
    hook_entry_with_timeout = [{"type": "command", "command": command, "timeout": 86400}]
    with_matcher = [{"matcher": "*", "hooks": hook_entry}]
    with_matcher_timeout = [{"matcher": "*", "hooks": hook_entry_with_timeout}]
    without_matcher = [{"hooks": hook_entry}]

    hooks = settings.get("hooks", {})

    hook_events = [
        ("UserPromptSubmit", without_matcher),
        ("PreToolUse", with_matcher),
        ("PostToolUse", with_matcher),
        ("PermissionRequest", with_matcher_timeout),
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
            # Check if our hook is already there
            existing = hooks[event]
            has_our_hook = any(
                any(
                    "claude-discord-bridge.py" in h.get("command", "")
                    for h in entry.get("hooks", [])
                )
                for entry in existing
            )
            if not has_our_hook:
                hooks[event].extend(config)

    settings["hooks"] = hooks

    # Write settings
    claude_dir.mkdir(exist_ok=True)
    settings_path.write_text(json.dumps(settings, indent=2))
    print(f"Hooks installed to {settings_path}")


def run_as_hook():
    """Run as a Claude Code hook (called by Claude Code)"""
    try:
        data = json.load(sys.stdin)
    except json.JSONDecodeError:
        sys.exit(1)

    session_id = data.get("session_id", "unknown")
    event = data.get("hook_event_name", "")
    cwd = data.get("cwd", "")
    tool_input = data.get("tool_input", {})

    # Build state object
    state = {
        "session_id": session_id,
        "cwd": cwd,
        "event": event,
        "pid": os.getppid(),
    }

    # Map events to status
    if event == "UserPromptSubmit":
        state["status"] = "processing"
    elif event == "PreToolUse":
        state["status"] = "running_tool"
        state["tool"] = data.get("tool_name")
        state["tool_input"] = tool_input
        if data.get("tool_use_id"):
            state["tool_use_id"] = data["tool_use_id"]
    elif event == "PostToolUse":
        state["status"] = "processing"
        state["tool"] = data.get("tool_name")
        state["tool_input"] = tool_input
        if data.get("tool_use_id"):
            state["tool_use_id"] = data["tool_use_id"]
    elif event == "PermissionRequest":
        state["status"] = "waiting_for_approval"
        state["tool"] = data.get("tool_name")
        state["tool_input"] = tool_input
        state["tool_use_id"] = data.get("tool_use_id", f"perm-{datetime.now().timestamp()}")
    elif event == "Notification":
        notification_type = data.get("notification_type")
        if notification_type == "permission_prompt":
            sys.exit(0)  # Handled by PermissionRequest
        elif notification_type == "idle_prompt":
            state["status"] = "waiting_for_input"
        else:
            state["status"] = "notification"
        state["notification_type"] = notification_type
        state["message"] = data.get("message")
    elif event == "Stop":
        state["status"] = "waiting_for_input"
    elif event == "SubagentStop":
        state["status"] = "waiting_for_input"
    elif event == "SessionStart":
        state["status"] = "waiting_for_input"
    elif event == "SessionEnd":
        state["status"] = "ended"
    elif event == "PreCompact":
        state["status"] = "compacting"
    else:
        state["status"] = "unknown"

    # Send to bridge socket
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(300)  # 5 minute timeout for permissions
        sock.connect(SOCKET_PATH)
        sock.sendall(json.dumps(state).encode())

        # For permission requests, wait for response
        if state.get("status") == "waiting_for_approval":
            response = sock.recv(4096)
            sock.close()

            if response:
                resp = json.loads(response.decode())
                decision = resp.get("decision", "ask")
                reason = resp.get("reason", "")

                if decision == "allow":
                    output = {
                        "hookSpecificOutput": {
                            "hookEventName": "PermissionRequest",
                            "decision": {"behavior": "allow"}
                        }
                    }
                    print(json.dumps(output))
                    sys.exit(0)
                elif decision == "deny":
                    output = {
                        "hookSpecificOutput": {
                            "hookEventName": "PermissionRequest",
                            "decision": {
                                "behavior": "deny",
                                "message": reason or "Denied via Discord"
                            }
                        }
                    }
                    print(json.dumps(output))
                    sys.exit(0)
        else:
            sock.close()

    except (socket.error, OSError, json.JSONDecodeError) as e:
        # Bridge not running - just exit silently
        pass

    sys.exit(0)


def main():
    """Main entry point"""
    if "--hook" in sys.argv:
        # Running as a hook - forward to bridge
        run_as_hook()
        return

    if "--install" in sys.argv:
        # Install hooks
        install_hooks()
        return

    # Running as bridge server
    print("Claude Discord Bridge")
    print("=" * 40)
    print(f"Bot Token: {'*' * 20}...{DISCORD_BOT_TOKEN[-4:]}")
    print(f"Channel ID: {DISCORD_CHANNEL_ID}")
    if DISCORD_USER_ID:
        print(f"Authorized User: {DISCORD_USER_ID}")
    print("=" * 40)
    print()
    print("Starting Discord bot...")
    print("Run with --install to set up Claude Code hooks")
    print()

    # Handle shutdown gracefully
    def shutdown(sig, frame):
        print("\nShutting down...")
        try:
            os.unlink(SOCKET_PATH)
        except:
            pass
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # Run the bot
    bot.run(DISCORD_BOT_TOKEN)


if __name__ == "__main__":
    main()
