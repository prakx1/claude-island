//
//  DiscordNotifier.swift
//  ClaudeIsland
//
//  Sends session notifications to Discord via webhook
//

import Foundation
import os.log

private let logger = Logger(subsystem: "com.claudeisland", category: "Discord")

/// Discord embed color constants
private enum DiscordColor {
    static let green = 0x57F287   // Session started, approved
    static let red = 0xED4245    // Session ended, denied
    static let blue = 0x5865F2   // Processing
    static let yellow = 0xFEE75C // Permission needed
    static let orange = 0xE67E22 // Running tool
    static let gray = 0x95A5A6   // Waiting
    static let purple = 0x9B59B6 // Notification
}

/// Discord webhook message structure
struct DiscordWebhookMessage: Codable {
    let content: String?
    let embeds: [DiscordEmbed]?
    let username: String?
    let avatarUrl: String?

    enum CodingKeys: String, CodingKey {
        case content, embeds, username
        case avatarUrl = "avatar_url"
    }
}

struct DiscordEmbed: Codable {
    let title: String?
    let description: String?
    let color: Int?
    let fields: [DiscordField]?
    let footer: DiscordFooter?
    let timestamp: String?
}

struct DiscordField: Codable {
    let name: String
    let value: String
    let inline: Bool?
}

struct DiscordFooter: Codable {
    let text: String
}

/// Manages Discord webhook notifications
class DiscordNotifier {
    static let shared = DiscordNotifier()

    private let session = URLSession.shared
    private let encoder: JSONEncoder = {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }()

    private init() {}

    // MARK: - Public API

    /// Send a session event notification to Discord
    func notifySessionEvent(_ event: HookEvent) {
        guard AppSettings.discordEnabled,
              AppSettings.isDiscordConfigured else {
            return
        }

        Task {
            await sendNotification(for: event)
        }
    }

    /// Send a permission approval notification
    func notifyPermissionApproved(sessionId: String, tool: String) {
        guard AppSettings.discordEnabled,
              AppSettings.isDiscordConfigured else {
            return
        }

        Task {
            let embed = DiscordEmbed(
                title: "Approved",
                description: "Tool `\(tool)` was approved",
                color: DiscordColor.green,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(String(sessionId.prefix(8)))"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )
            await send(embeds: [embed])
        }
    }

    /// Send a permission denial notification
    func notifyPermissionDenied(sessionId: String, tool: String, reason: String?) {
        guard AppSettings.discordEnabled,
              AppSettings.isDiscordConfigured else {
            return
        }

        Task {
            let description = reason.map { "Tool `\(tool)` was denied: \($0)" }
                ?? "Tool `\(tool)` was denied"

            let embed = DiscordEmbed(
                title: "Denied",
                description: description,
                color: DiscordColor.red,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(String(sessionId.prefix(8)))"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )
            await send(embeds: [embed])
        }
    }

    /// Test the webhook connection
    func testConnection() async -> Bool {
        guard AppSettings.isDiscordConfigured else {
            return false
        }

        let embed = DiscordEmbed(
            title: "Claude Island Connected",
            description: "Discord notifications are now enabled. You'll receive updates about your Claude Code sessions here.",
            color: DiscordColor.green,
            fields: nil,
            footer: DiscordFooter(text: "Claude Island"),
            timestamp: ISO8601DateFormatter().string(from: Date())
        )

        return await send(embeds: [embed])
    }

    // MARK: - Private

    private func sendNotification(for event: HookEvent) async {
        let sessionId = String(event.sessionId.prefix(8))
        let cwd = event.cwd
        let eventType = event.event
        let tool = event.tool ?? ""

        var embed: DiscordEmbed?

        switch eventType {
        case "SessionStart":
            embed = DiscordEmbed(
                title: "Session Started",
                description: "**Directory:** `\(cwd)`",
                color: DiscordColor.green,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(sessionId)"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        case "SessionEnd":
            embed = DiscordEmbed(
                title: "Session Ended",
                description: "**Directory:** `\(cwd)`",
                color: DiscordColor.red,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(sessionId)"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        case "UserPromptSubmit":
            embed = DiscordEmbed(
                title: "Processing Prompt",
                description: "Claude is now working...",
                color: DiscordColor.blue,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(sessionId) | \(cwd)"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        case "PreToolUse":
            if event.status != "waiting_for_approval" {
                let toolInput = formatToolInput(event.toolInput, toolName: tool)
                embed = DiscordEmbed(
                    title: "Running Tool: \(tool)",
                    description: toolInput,
                    color: DiscordColor.orange,
                    fields: nil,
                    footer: DiscordFooter(text: "Session: \(sessionId)"),
                    timestamp: ISO8601DateFormatter().string(from: Date())
                )
            }

        case "PermissionRequest":
            let toolInput = formatToolInput(event.toolInput, toolName: tool)
            embed = DiscordEmbed(
                title: "Permission Required",
                description: "**Tool:** `\(tool)`\n\n\(toolInput)",
                color: DiscordColor.yellow,
                fields: [
                    DiscordField(name: "Session", value: "`\(sessionId)`", inline: true),
                    DiscordField(name: "Directory", value: "`\(cwd)`", inline: true)
                ],
                footer: DiscordFooter(text: "Approve in Claude Island app"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        case "Stop", "SubagentStop":
            embed = DiscordEmbed(
                title: "Waiting for Input",
                description: "Claude has finished and is waiting for your next prompt.",
                color: DiscordColor.gray,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(sessionId)"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        case "Notification":
            let notificationType = event.notificationType ?? "unknown"
            if notificationType == "permission_prompt" {
                return // Handled by PermissionRequest
            }
            let message = event.message ?? ""
            embed = DiscordEmbed(
                title: notificationType.replacingOccurrences(of: "_", with: " ").capitalized,
                description: message.isEmpty ? "_No message_" : String(message.prefix(1000)),
                color: DiscordColor.purple,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(sessionId)"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        case "PreCompact":
            embed = DiscordEmbed(
                title: "Compacting Context",
                description: "Claude is summarizing the conversation to save context space.",
                color: DiscordColor.blue,
                fields: nil,
                footer: DiscordFooter(text: "Session: \(sessionId)"),
                timestamp: ISO8601DateFormatter().string(from: Date())
            )

        default:
            return
        }

        if let embed = embed {
            _ = await send(embeds: [embed])
        }
    }

    private func formatToolInput(_ toolInput: [String: AnyCodable]?, toolName: String) -> String {
        guard let input = toolInput else {
            return "_No input_"
        }

        switch toolName {
        case "Bash":
            let cmd = (input["command"]?.value as? String) ?? ""
            let truncated = cmd.count > 500 ? String(cmd.prefix(500)) + "..." : cmd
            return "```bash\n\(truncated)\n```"

        case "Write":
            let path = (input["file_path"]?.value as? String) ?? "unknown"
            let content = (input["content"]?.value as? String) ?? ""
            let preview = content.count > 200 ? String(content.prefix(200)) + "..." : content
            return "**File:** `\(path)`\n```\n\(preview)\n```"

        case "Edit":
            let path = (input["file_path"]?.value as? String) ?? "unknown"
            let old = String(((input["old_string"]?.value as? String) ?? "").prefix(100))
            let new = String(((input["new_string"]?.value as? String) ?? "").prefix(100))
            return "**File:** `\(path)`\n**Replace:** `\(old)...`\n**With:** `\(new)...`"

        case "Read":
            let path = (input["file_path"]?.value as? String) ?? "unknown"
            return "**File:** `\(path)`"

        default:
            if let data = try? JSONSerialization.data(withJSONObject: input.mapValues { $0.value }, options: .prettyPrinted),
               let formatted = String(data: data, encoding: .utf8) {
                let truncated = formatted.count > 500 ? String(formatted.prefix(500)) + "..." : formatted
                return "```json\n\(truncated)\n```"
            }
            return "_Complex input_"
        }
    }

    @discardableResult
    private func send(embeds: [DiscordEmbed]) async -> Bool {
        guard let url = URL(string: AppSettings.discordWebhookUrl) else {
            logger.error("Invalid webhook URL")
            return false
        }

        let message = DiscordWebhookMessage(
            content: nil,
            embeds: embeds,
            username: "Claude Island",
            avatarUrl: nil
        )

        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")

        do {
            request.httpBody = try encoder.encode(message)
            let (_, response) = try await session.data(for: request)

            if let httpResponse = response as? HTTPURLResponse {
                if httpResponse.statusCode == 204 || httpResponse.statusCode == 200 {
                    logger.debug("Discord notification sent successfully")
                    return true
                } else {
                    logger.error("Discord webhook failed with status: \(httpResponse.statusCode)")
                    return false
                }
            }
        } catch {
            logger.error("Failed to send Discord notification: \(error.localizedDescription)")
        }

        return false
    }
}
