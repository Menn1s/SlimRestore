import Foundation

enum OperationMode: String, CaseIterable, Identifiable {
    case cleanSlate = "clean_slate"
    case inPlaceShrink = "in_place_shrink"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .cleanSlate: return "Custom Backup Restore"
        case .inPlaceShrink: return "Quick iMessage Photo Shrink (No Wipe)"
        }
    }

    var subtitle: String {
        switch self {
        case .cleanSlate:
            return "Choose exact data & apps to keep — ideal for a fresh start, clearing System Data bloat, or fixing iOS glitches."
        case .inPlaceShrink:
            return "Keeps your whole iPhone intact and shrinks iMessage photos/videos to 0 bytes while preserving all texts, stickers, Contacts & Keychain."
        }
    }

    var icon: String {
        switch self {
        case .cleanSlate: return "slider.horizontal.3"
        case .inPlaceShrink: return "photo.badge.minus"
        }
    }
}

enum RestoreStrategy: String, CaseIterable, Identifiable {
    case eraseFirst = "erase_first"
    case keepInstalledApps = "keep_installed_apps"

    var id: String { rawValue }

    var title: String {
        switch self {
        case .eraseFirst: return "Erase iPhone First (Recommended for Clean Slate & Fixing Bugs)"
        case .keepInstalledApps: return "Keep Installed Apps (No Factory Erase)"
        }
    }

    var subtitle: String {
        switch self {
        case .eraseFirst:
            return "Factory-resets iOS so corrupted caches, System Data, and broken Wallpaper/Settings databases are rebuilt from scratch, then restores only what you picked."
        case .keepInstalledApps:
            return "Streams selected slices onto your current phone without erasing installed apps. Best when you just want to update or recover specific slices."
        }
    }
}

enum WizardStep: Int, CaseIterable, Identifiable {
    case connectAndBackup = 0
    case inspectAndSelect = 1
    case buildAndVerify = 2
    case wipeAndRestore = 3

    var id: Int { rawValue }

    var title: String {
        switch self {
        case .connectAndBackup: return "1. Back Up or Pick"
        case .inspectAndSelect: return "2. Choose What to Keep"
        case .buildAndVerify: return "3. Build & Verify"
        case .wipeAndRestore: return "4. Restore to iPhone"
        }
    }

    var subtitle: String {
        switch self {
        case .connectAndBackup: return "Take a safe local backup or choose an existing one"
        case .inspectAndSelect: return "Pick slices, apps & iMessage media to keep"
        case .buildAndVerify: return "Create & audit an isolated APFS clone"
        case .wipeAndRestore: return "Verify device readiness & restore over USB"
        }
    }

    var icon: String {
        switch self {
        case .connectAndBackup: return "iphone.gen3"
        case .inspectAndSelect: return "slider.horizontal.3"
        case .buildAndVerify: return "scissors"
        case .wipeAndRestore: return "arrow.clockwise.icloud"
        }
    }
}

struct ConnectedDevice: Codable, Identifiable, Hashable {
    let udid: String
    let connectionType: String
    let deviceName: String
    let productType: String
    let modelName: String
    let productVersion: String
    let buildVersion: String
    let serialNumber: String
    let totalDataBytes: Int64
    let availableDataBytes: Int64
    let usedDataBytes: Int64
    let willEncrypt: Bool
    let findMyEnabled: Bool?
    let activationState: String?
    let macFreeBytes: Int64?
    let error: String?

    var id: String { udid }

    var usedFraction: Double {
        guard totalDataBytes > 0 else { return 0 }
        return min(1.0, max(0.0, Double(usedDataBytes) / Double(totalDataBytes)))
    }

    enum CodingKeys: String, CodingKey {
        case udid
        case connectionType = "connection_type"
        case deviceName = "device_name"
        case productType = "product_type"
        case modelName = "model_name"
        case productVersion = "product_version"
        case buildVersion = "build_version"
        case serialNumber = "serial_number"
        case totalDataBytes = "total_data_bytes"
        case availableDataBytes = "available_data_bytes"
        case usedDataBytes = "used_data_bytes"
        case willEncrypt = "will_encrypt"
        case findMyEnabled = "find_my_enabled"
        case activationState = "activation_state"
        case macFreeBytes = "mac_free_bytes"
        case error
    }
}

struct BackupSummary: Codable, Identifiable, Hashable {
    let path: String
    let udid: String
    let deviceName: String
    let productType: String
    let productVersion: String
    let buildVersion: String
    let serialNumber: String
    let isEncrypted: Bool
    let snapshotState: String
    let lastBackupDate: String?
    let hasManifestDb: Bool
    let isPruned: Bool?

    var id: String { path }

    enum CodingKeys: String, CodingKey {
        case path, udid
        case deviceName = "device_name"
        case productType = "product_type"
        case productVersion = "product_version"
        case buildVersion = "build_version"
        case serialNumber = "serial_number"
        case isEncrypted = "is_encrypted"
        case snapshotState = "snapshot_state"
        case lastBackupDate = "last_backup_date"
        case hasManifestDb = "has_manifest_db"
        case isPruned = "is_pruned"
    }
}

struct SliceStat: Codable, Identifiable, Hashable {
    let id: String
    let title: String
    let subtitle: String
    let icon: String
    let defaultSelected: Bool
    let requiresEncryption: Bool
    let notes: String
    let recommendedWith: [String]
    let fileCount: Int
    let totalBytes: Int64

    enum CodingKeys: String, CodingKey {
        case id, title, subtitle, icon, notes
        case defaultSelected = "default_selected"
        case requiresEncryption = "requires_encryption"
        case recommendedWith = "recommended_with"
        case fileCount = "file_count"
        case totalBytes = "total_bytes"
    }
}

struct AppStat: Codable, Identifiable, Hashable {
    let bundleId: String
    let displayName: String
    let fileCount: Int
    let totalBytes: Int64
    let domains: [String]

    var id: String { bundleId }

    enum CodingKeys: String, CodingKey {
        case bundleId = "bundle_id"
        case displayName = "display_name"
        case fileCount = "file_count"
        case totalBytes = "total_bytes"
        case domains
    }
}

struct BloatStat: Codable, Hashable {
    let fileCount: Int
    let totalBytes: Int64

    enum CodingKeys: String, CodingKey {
        case fileCount = "file_count"
        case totalBytes = "total_bytes"
    }
}

struct DomainByteStat: Codable, Identifiable, Hashable {
    let domain: String
    let totalBytes: Int64

    var id: String { domain }

    enum CodingKeys: String, CodingKey {
        case domain
        case totalBytes = "total_bytes"
    }
}

struct IMessageMediaStats: Codable, Hashable {
    let totalMessages: Int
    let imageCount: Int
    let imageBytes: Int64
    let videoCount: Int
    let videoBytes: Int64
    let stickerCount: Int
    let stickerBytes: Int64
    let audioCount: Int
    let audioBytes: Int64
    let otherCount: Int
    let otherBytes: Int64
    let imageOnlyMessages: Int
    let mixedTextImageMessages: Int

    enum CodingKeys: String, CodingKey {
        case totalMessages = "total_messages"
        case imageCount = "image_count"
        case imageBytes = "image_bytes"
        case videoCount = "video_count"
        case videoBytes = "video_bytes"
        case stickerCount = "sticker_count"
        case stickerBytes = "sticker_bytes"
        case audioCount = "audio_count"
        case audioBytes = "audio_bytes"
        case otherCount = "other_count"
        case otherBytes = "other_bytes"
        case imageOnlyMessages = "image_only_messages"
        case mixedTextImageMessages = "mixed_text_image_messages"
    }
}

struct MessageCleanSummary: Codable, Hashable {
    let deletedAttachments: Int
    let deletedImages: Int
    let deletedVideos: Int
    let preservedStickers: Int
    let deletedEmptyMessages: Int
    let updatedMixedMessages: Int
    let reclaimedBytes: Int64
    let warnings: [String]

    enum CodingKeys: String, CodingKey {
        case warnings
        case deletedAttachments = "deleted_attachments"
        case deletedImages = "deleted_images"
        case deletedVideos = "deleted_videos"
        case preservedStickers = "preserved_stickers"
        case deletedEmptyMessages = "deleted_empty_messages"
        case updatedMixedMessages = "updated_mixed_messages"
        case reclaimedBytes = "reclaimed_bytes"
    }
}

struct AnalysisReport: Codable {
    let summary: BackupSummary
    let totalFiles: Int
    let totalBytes: Int64
    let slices: [SliceStat]
    let apps: [AppStat]
    let systemBloat: BloatStat
    let topDomains: [DomainByteStat]
    let imessageMedia: IMessageMediaStats?

    enum CodingKeys: String, CodingKey {
        case summary, slices, apps
        case totalFiles = "total_files"
        case totalBytes = "total_bytes"
        case systemBloat = "system_bloat"
        case topDomains = "top_domains"
        case imessageMedia = "imessage_media"
    }
}

struct VerificationCheck: Codable, Identifiable, Hashable {
    let name: String
    let passed: Bool
    let detail: String

    var id: String { name }
}

struct VerificationReport: Codable {
    let passed: Bool
    let isEncrypted: Bool?
    let fileCount: Int?
    let directoryCount: Int?
    let domains: [String]?
    let checks: [VerificationCheck]
    let errors: [String]

    enum CodingKeys: String, CodingKey {
        case passed, domains, checks, errors
        case isEncrypted = "is_encrypted"
        case fileCount = "file_count"
        case directoryCount = "directory_count"
    }
}

struct PruneOutput: Codable {
    let sourceDir: String
    let outputDir: String
    let isEncrypted: Bool
    let selectedSlices: [String]
    let selectedApps: [String]
    let keptFiles: Int
    let keptDirectories: Int
    let keptSymlinks: Int
    let droppedRows: Int
    let keptBytes: Int64
    let droppedBytes: Int64
    let clonedBlobs: Int
    let copiedBlobs: Int
    let hasSystemFiles: Bool
    let warnings: [String]
    let verification: VerificationReport
    let messageCleanSummary: MessageCleanSummary?
    let mode: String?
    let zeroedBlobs: Int?

    enum CodingKeys: String, CodingKey {
        case warnings, verification, mode
        case sourceDir = "source_dir"
        case outputDir = "output_dir"
        case isEncrypted = "is_encrypted"
        case selectedSlices = "selected_slices"
        case selectedApps = "selected_apps"
        case keptFiles = "kept_files"
        case keptDirectories = "kept_directories"
        case keptSymlinks = "kept_symlinks"
        case droppedRows = "dropped_rows"
        case keptBytes = "kept_bytes"
        case droppedBytes = "dropped_bytes"
        case clonedBlobs = "cloned_blobs"
        case copiedBlobs = "copied_blobs"
        case hasSystemFiles = "has_system_files"
        case messageCleanSummary = "message_clean_summary"
        case zeroedBlobs = "zeroed_blobs"
    }
}

struct DevicesResponse: Codable {
    let devices: [ConnectedDevice]
}

struct DiscoverResponse: Codable {
    let defaultRoot: String
    let backups: [BackupSummary]

    enum CodingKeys: String, CodingKey {
        case defaultRoot = "default_root"
        case backups
    }
}

struct EncryptionResponse: Codable {
    let udid: String
    let willEncrypt: Bool

    enum CodingKeys: String, CodingKey {
        case udid
        case willEncrypt = "will_encrypt"
    }
}

struct BackupCreateResponse: Codable {
    let udid: String
    let backupDir: String
    let isEncrypted: Bool

    enum CodingKeys: String, CodingKey {
        case udid
        case backupDir = "backup_dir"
        case isEncrypted = "is_encrypted"
    }
}

struct RestoreResponse: Codable {
    let udid: String
    let backupDir: String

    enum CodingKeys: String, CodingKey {
        case udid
        case backupDir = "backup_dir"
    }
}

struct LogEntry: Identifiable {
    let id = UUID()
    let timestamp = Date()
    let level: Level
    let message: String

    enum Level {
        case info, success, warning, error
    }
}

enum Formatters {
    static func bytes(_ count: Int64) -> String {
        let fmt = ByteCountFormatter()
        fmt.allowedUnits = [.useBytes, .useKB, .useMB, .useGB, .useTB]
        fmt.countStyle = .file
        return fmt.string(fromByteCount: count)
    }

    static func isoDate(_ iso: String?) -> String {
        guard let iso = iso, !iso.isEmpty else { return "Unknown date" }
        let parser = ISO8601DateFormatter()
        parser.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let d = parser.date(from: iso) {
            return displayDate(d)
        }
        let fallback = DateFormatter()
        fallback.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        fallback.timeZone = TimeZone(secondsFromGMT: 0)
        if let d = fallback.date(from: String(iso.prefix(19))) {
            return displayDate(d)
        }
        return iso
    }

    private static func displayDate(_ date: Date) -> String {
        let out = DateFormatter()
        out.dateStyle = .medium
        out.timeStyle = .short
        return out.string(from: date)
    }
}
