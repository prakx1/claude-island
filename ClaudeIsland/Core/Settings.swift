//
//  Settings.swift
//  ClaudeIsland
//
//  App settings manager using UserDefaults
//

import Foundation

/// Available notification sounds
enum NotificationSound: String, CaseIterable {
    case none = "None"
    case pop = "Pop"
    case ping = "Ping"
    case tink = "Tink"
    case glass = "Glass"
    case blow = "Blow"
    case bottle = "Bottle"
    case frog = "Frog"
    case funk = "Funk"
    case hero = "Hero"
    case morse = "Morse"
    case purr = "Purr"
    case sosumi = "Sosumi"
    case submarine = "Submarine"
    case basso = "Basso"

    /// The system sound name to use with NSSound, or nil for no sound
    var soundName: String? {
        self == .none ? nil : rawValue
    }
}

enum AppSettings {
    private static let defaults = UserDefaults.standard

    // MARK: - Keys

    private enum Keys {
        static let notificationSound = "notificationSound"
        static let discordEnabled = "discordEnabled"
        static let discordBotToken = "discordBotToken"
        static let discordChannelId = "discordChannelId"
        static let discordWebhookUrl = "discordWebhookUrl"
    }

    // MARK: - Notification Sound

    /// The sound to play when Claude finishes and is ready for input
    static var notificationSound: NotificationSound {
        get {
            guard let rawValue = defaults.string(forKey: Keys.notificationSound),
                  let sound = NotificationSound(rawValue: rawValue) else {
                return .pop // Default to Pop
            }
            return sound
        }
        set {
            defaults.set(newValue.rawValue, forKey: Keys.notificationSound)
        }
    }

    // MARK: - Discord Settings

    /// Whether Discord notifications are enabled
    static var discordEnabled: Bool {
        get { defaults.bool(forKey: Keys.discordEnabled) }
        set { defaults.set(newValue, forKey: Keys.discordEnabled) }
    }

    /// Discord webhook URL for sending notifications
    static var discordWebhookUrl: String {
        get { defaults.string(forKey: Keys.discordWebhookUrl) ?? "" }
        set { defaults.set(newValue, forKey: Keys.discordWebhookUrl) }
    }

    /// Check if Discord is properly configured
    static var isDiscordConfigured: Bool {
        !discordWebhookUrl.isEmpty && discordWebhookUrl.contains("discord.com/api/webhooks")
    }
}
