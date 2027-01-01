import AppKit
import Foundation
import SwiftUI

@MainActor
final class AppState: ObservableObject {
    let backend = BackendRunner()

    @Published var currentStep: WizardStep = .connectAndBackup
    @Published var operationMode: OperationMode = .cleanSlate
    @Published var restoreStrategy: RestoreStrategy = .eraseFirst
    @Published var showPrunedBackupsInStep1: Bool = false

    // Step 1: Devices & Backups
    @Published var devices: [ConnectedDevice] = []
    @Published var selectedDeviceUDID: String?
    @Published var discoveredBackups: [BackupSummary] = []
    @Published var selectedBackupPath: String = ""
    @Published var backupRootPath: String = {
        let home = FileManager.default.homeDirectoryForCurrentUser
        return home.appendingPathComponent("SlimRestore-Backups").path
    }()

    // Password (kept in memory only; never persisted to disk)
    @Published var backupPassword: String = ""
    @Published var showEncryptionSheet: Bool = false
    @Published var showPasswordPromptSheet: Bool = false
    @Published var passwordPromptError: String?

    // Step 2: Analysis & Selection
    @Published var analysis: AnalysisReport?
    @Published var selectedSliceIDs: Set<String> = ["photos", "messages", "keychain", "wifi_bluetooth", "contacts"]
    @Published var selectedAppBundleIDs: Set<String> = []
    @Published var includePhotoThumbnails: Bool = false
    @Published var stripIMessageImages: Bool = false
    @Published var stripIMessageVideos: Bool = false
    @Published var preserveIMessageStickers: Bool = true
    @Published var deleteEmptyMediaMessages: Bool = true
    @Published var preserveLayoutSettingsInPlace: Bool = true
    @Published var appSearchText: String = ""

    // Step 3: Pruned Build & Verification
    @Published var prunedOutputDir: String = ""
    @Published var pruneResult: PruneOutput?
    @Published var lastBuiltFingerprint: String = ""

    // Step 4: Restore Settings
    @Published var restorePreserveSettings: Bool = true
    @Published var restoreSystemFiles: String = "auto" // auto | true | false
    @Published var restoreRemoveMissing: Bool = false
    @Published var restoreCopyBackup: Bool = false
    @Published var restoreReboot: Bool = true
    @Published var showAdvancedRestoreFlags: Bool = false
    @Published var restoreCompleted: Bool = false
    @Published var confirmedBackupSafe: Bool = false
    @Published var confirmedPhoneErased: Bool = false
    @Published var confirmedFindMyOff: Bool = false

    // Shared Activity State
    @Published var isBusy: Bool = false
    @Published var busyTitle: String = ""
    @Published var progressPercent: Double = 0
    @Published var statusMessage: String = "Ready"
    @Published var errorBanner: String?
    @Published var logs: [LogEntry] = []
    @Published var showLogs: Bool = false

    var selectedDevice: ConnectedDevice? {
        devices.first { $0.udid == selectedDeviceUDID } ?? devices.first
    }

    var selectedBackupSummary: BackupSummary? {
        discoveredBackups.first { $0.path == selectedBackupPath }
    }

    var filteredApps: [AppStat] {
        guard let analysis = analysis else { return [] }
        let q = appSearchText.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if q.isEmpty { return analysis.apps }
        return analysis.apps.filter {
            $0.displayName.lowercased().contains(q) || $0.bundleId.lowercased().contains(q)
        }
    }

    var estimatedIMessageMediaSavings: Int64 {
        guard (operationMode == .inPlaceShrink || selectedSliceIDs.contains("messages")),
              let im = analysis?.imessageMedia
        else { return 0 }
        var saved: Int64 = 0
        if stripIMessageImages { saved += im.imageBytes }
        if stripIMessageVideos { saved += im.videoBytes }
        return saved
    }

    var isInPlaceResult: Bool {
        pruneResult?.mode == "in_place_shrink"
    }

    var isLayoutOnlyResult: Bool {
        guard let res = pruneResult, res.mode != "in_place_shrink" else { return false }
        let slices = Set(res.selectedSlices)
        return res.selectedApps.isEmpty
            && !slices.isEmpty
            && slices.isSubset(of: ["photos", "layout_settings", "wifi_bluetooth", "keychain"])
    }

    var isNoWipeRestore: Bool {
        if isInPlaceResult || isLayoutOnlyResult {
            return true
        }
        return restoreStrategy == .keepInstalledApps
    }

    var currentSelectionFingerprint: String {
        let slices = selectedSliceIDs.sorted().joined(separator: ",")
        let apps = selectedAppBundleIDs.sorted().joined(separator: ",")
        return [
            selectedBackupPath,
            operationMode.rawValue,
            slices,
            apps,
            String(includePhotoThumbnails),
            String(stripIMessageImages),
            String(stripIMessageVideos),
            String(preserveIMessageStickers),
            String(deleteEmptyMediaMessages),
            String(preserveLayoutSettingsInPlace),
        ].joined(separator: "|")
    }

    var isPruneResultStale: Bool {
        pruneResult != nil && !lastBuiltFingerprint.isEmpty && lastBuiltFingerprint != currentSelectionFingerprint
    }

    var visibleBackupsInStep1: [BackupSummary] {
        if showPrunedBackupsInStep1 {
            return discoveredBackups
        }
        let fullOnly = discoveredBackups.filter { $0.isPruned != true }
        return fullOnly.isEmpty ? discoveredBackups : fullOnly
    }

    var isDeviceUnlockedAndActivated: Bool {
        guard let dev = selectedDevice else { return false }
        return dev.error == nil && dev.activationState != "Unactivated"
    }

    var isFindMyOffOnDevice: Bool? {
        guard let dev = selectedDevice, let fmip = dev.findMyEnabled else { return nil }
        return !fmip
    }

    var isIOSVersionCompatible: Bool {
        guard let dev = selectedDevice,
              dev.error == nil,
              let backupVer = analysis?.summary.productVersion ?? selectedBackupSummary?.productVersion
        else { return true }
        return AppState.compareVersions(dev.productVersion, backupVer) >= 0
    }

    var hasLowMacSpaceForBackup: Bool {
        guard let dev = selectedDevice,
              let macFree = dev.macFreeBytes,
              macFree > 0,
              dev.usedDataBytes > 0
        else { return false }
        return macFree < (dev.usedDataBytes + 2_000_000_000)
    }

    var selectedSliceTitles: [String] {
        guard let analysis = analysis else {
            return selectedSliceIDs.sorted()
        }
        return analysis.slices
            .filter { selectedSliceIDs.contains($0.id) }
            .map { $0.title }
    }

    private static func compareVersions(_ lhs: String, _ rhs: String) -> Int {
        let lp = lhs.split(separator: ".").map { Int($0) ?? 0 }
        let rp = rhs.split(separator: ".").map { Int($0) ?? 0 }
        let n = max(lp.count, rp.count)
        for i in 0..<n {
            let lv = i < lp.count ? lp[i] : 0
            let rv = i < rp.count ? rp[i] : 0
            if lv != rv { return lv < rv ? -1 : 1 }
        }
        return 0
    }

    var estimatedSelectedBytes: Int64 {
        guard let analysis = analysis else { return 0 }
        let sliceBytes = analysis.slices
            .filter { selectedSliceIDs.contains($0.id) }
            .reduce(Int64(0)) { $0 + $1.totalBytes }
        let appBytes = analysis.apps
            .filter { selectedAppBundleIDs.contains($0.bundleId) }
            .reduce(Int64(0)) { $0 + $1.totalBytes }
        return max(0, sliceBytes + appBytes - estimatedIMessageMediaSavings)
    }

    var estimatedReclaimedBytes: Int64 {
        guard let analysis = analysis else { return 0 }
        return max(0, analysis.totalBytes - estimatedSelectedBytes)
    }

    func log(_ message: String, level: LogEntry.Level = .info) {
        logs.append(LogEntry(level: level, message: message))
        if logs.count > 400 {
            logs.removeFirst(logs.count - 400)
        }
    }

    func cancelActiveOperation() {
        backend.cancelActive()
        log("Cancellation requested by user.", level: .warning)
    }

    // MARK: - Step 1 Actions

    func refreshAll() async {
        await refreshDevices()
        await refreshLocalBackups()
    }

    func refreshDevices() async {
        errorBanner = nil
        do {
            let res: DevicesResponse = try await backend.run(args: ["devices"])
            devices = res.devices
            if selectedDeviceUDID == nil || !devices.contains(where: { $0.udid == selectedDeviceUDID }) {
                selectedDeviceUDID = devices.first?.udid
            }
            if devices.isEmpty {
                log("No USB iPhone detected. Connect via cable and tap Trust.", level: .info)
            } else {
                let d = devices[0]
                log("Detected \(d.deviceName) (\(d.modelName), iOS \(d.productVersion))", level: .success)
            }
        } catch {
            errorBanner = error.localizedDescription
            log("Device scan failed: \(error.localizedDescription)", level: .error)
        }
    }

    func refreshLocalBackups() async {
        do {
            var args = ["discover"]
            if !backupRootPath.isEmpty {
                args += ["--extra-root", backupRootPath]
            }
            let slicedRoot = defaultSlicedRoot().path
            args += ["--extra-root", slicedRoot]
            let home = FileManager.default.homeDirectoryForCurrentUser
            for legacyName in ["iPhoneBackupSlicer-Backups", "iPhoneBackupSlicer-Output"] {
                let legacyPath = home.appendingPathComponent(legacyName).path
                if FileManager.default.fileExists(atPath: legacyPath) {
                    args += ["--extra-root", legacyPath]
                }
            }
            let res: DiscoverResponse = try await backend.run(args: args)
            discoveredBackups = res.backups
            if selectedBackupPath.isEmpty,
               let first = res.backups.first(where: { $0.isPruned != true }) ?? res.backups.first {
                selectedBackupPath = first.path
                suggestPrunedOutputPath(for: first.path)
            }
            log("Discovered \(res.backups.count) local backup(s).", level: .info)
        } catch {
            log("Backup discovery note: \(error.localizedDescription)", level: .warning)
        }
    }

    func defaultSlicedRoot() -> URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("SlimRestore-Output")
    }

    func suggestPrunedOutputPath(for sourcePath: String) {
        let srcURL = URL(fileURLWithPath: sourcePath)
        let udid = srcURL.lastPathComponent
        let fmt = DateFormatter()
        fmt.dateFormat = "yyyyMMdd-HHmm"
        let stamp = fmt.string(from: Date())
        prunedOutputDir = defaultSlicedRoot()
            .appendingPathComponent("sliced-\(stamp)")
            .appendingPathComponent(udid)
            .path
    }

    func chooseFolder(title: String, initialPath: String? = nil) -> String? {
        let panel = NSOpenPanel()
        panel.title = title
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = true
        if let initialPath = initialPath, !initialPath.isEmpty {
            panel.directoryURL = URL(fileURLWithPath: initialPath)
        }
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    func enableEncryption(newPassword: String, oldPassword: String) async {
        guard let dev = selectedDevice else { return }
        isBusy = true
        busyTitle = "Updating Backup Encryption"
        progressPercent = 0
        errorBanner = nil
        statusMessage = "Check your iPhone screen and enter your device passcode..."
        log("Requesting encrypted backup setup on \(dev.deviceName)...", level: .info)

        defer { isBusy = false }

        do {
            var env: [String: String] = ["SLICER_NEW_PASSWORD": newPassword]
            if !oldPassword.isEmpty {
                env["SLICER_OLD_PASSWORD"] = oldPassword
            }
            let res: EncryptionResponse = try await backend.run(
                args: ["enable-encryption", "--udid", dev.udid],
                env: env
            ) { [weak self] pct, msg in
                Task { @MainActor in
                    self?.progressPercent = pct
                    self?.statusMessage = msg
                }
            }
            if res.willEncrypt {
                backupPassword = newPassword
                log("Encrypted local backups enabled on \(dev.deviceName).", level: .success)
            } else {
                log("Backup encryption updated (will_encrypt=\(res.willEncrypt)).", level: .info)
            }
            showEncryptionSheet = false
            await refreshDevices()
        } catch {
            errorBanner = error.localizedDescription
            log("Failed to configure backup encryption: \(error.localizedDescription)", level: .error)
        }
    }

    func startFullBackup() async {
        guard let dev = selectedDevice else { return }
        isBusy = true
        busyTitle = "Backing Up \(dev.deviceName)"
        progressPercent = 0
        errorBanner = nil
        statusMessage = "Starting full local backup to \(backupRootPath)..."
        log("Starting MobileBackup2 full backup for \(dev.udid) -> \(backupRootPath)", level: .info)

        defer { isBusy = false }

        do {
            // Never overwrite an existing full backup inside backupRootPath/<udid>
            var effectiveBackupRoot = backupRootPath
            let existingDeviceBackup = URL(fileURLWithPath: backupRootPath)
                .appendingPathComponent(dev.udid)
                .appendingPathComponent("Manifest.db")
            if FileManager.default.fileExists(atPath: existingDeviceBackup.path) {
                let fmt = DateFormatter()
                fmt.dateFormat = "yyyyMMdd-HHmm"
                let stamp = fmt.string(from: Date())
                effectiveBackupRoot = URL(fileURLWithPath: backupRootPath)
                    .appendingPathComponent("backup-\(stamp)")
                    .path
                log("Existing backup detected — saving new full backup safely to \(effectiveBackupRoot)/\(dev.udid)", level: .info)
            }

            let res: BackupCreateResponse = try await backend.run(
                args: ["backup", "--udid", dev.udid, "--backup-root", effectiveBackupRoot]
            ) { [weak self] pct, msg in
                Task { @MainActor in
                    self?.progressPercent = pct
                    self?.statusMessage = msg
                }
            }
            selectedBackupPath = res.backupDir
            suggestPrunedOutputPath(for: res.backupDir)
            log("Backup completed cleanly: \(res.backupDir) (encrypted=\(res.isEncrypted))", level: .success)
            await refreshLocalBackups()
            currentStep = .inspectAndSelect
            await analyzeSelectedBackup()
        } catch {
            errorBanner = error.localizedDescription
            log("Backup failed: \(error.localizedDescription)", level: .error)
        }
    }

    // MARK: - Step 2 Actions

    func analyzeSelectedBackup() async {
        guard !selectedBackupPath.isEmpty else {
            errorBanner = "Select or create a backup first."
            return
        }
        isBusy = true
        busyTitle = "Analyzing Backup Manifest"
        progressPercent = 0
        errorBanner = nil
        passwordPromptError = nil
        statusMessage = "Reading Manifest.db and categorizing slices..."
        log("Analyzing backup: \(selectedBackupPath)", level: .info)

        defer { isBusy = false }

        do {
            var args = ["analyze", selectedBackupPath]
            if includePhotoThumbnails {
                args.append("--include-thumbnails")
            }
            var env: [String: String] = [:]
            if !backupPassword.isEmpty {
                env["SLICER_BACKUP_PASSWORD"] = backupPassword
            }
            let report: AnalysisReport = try await backend.run(args: args, env: env)
            analysis = report
            // Apply smart default selection (filtering out encrypted-only slices if backup isn't encrypted)
            var defaults = Set(report.slices.filter { $0.defaultSelected }.map { $0.id })
            if !report.summary.isEncrypted {
                for s in report.slices where s.requiresEncryption {
                    defaults.remove(s.id)
                }
            }
            selectedSliceIDs = defaults
            selectedAppBundleIDs = []
            suggestPrunedOutputPath(for: selectedBackupPath)
            showPasswordPromptSheet = false
            log(
                "Analyzed \(report.totalFiles) files (\(Formatters.bytes(report.totalBytes))), \(report.apps.count) third-party apps.",
                level: .success
            )
            currentStep = .inspectAndSelect
        } catch let err as BackendError where err.code == "password_required" || err.code == "wrong_password" {
            passwordPromptError = err.code == "wrong_password" ? err.message : nil
            showPasswordPromptSheet = true
            log("Backup is encrypted — waiting for backup password.", level: .info)
        } catch {
            errorBanner = error.localizedDescription
            log("Analysis failed: \(error.localizedDescription)", level: .error)
        }
    }

    func applyPresetPhotosMessagesKeychainWifi() {
        var set: Set<String> = ["photos", "messages", "wifi_bluetooth", "contacts"]
        if analysis?.summary.isEncrypted == true {
            set.insert("keychain")
        }
        selectedSliceIDs = set
        selectedAppBundleIDs = []
    }

    func applyPresetPhotosMessagesOnly() {
        selectedSliceIDs = ["photos", "messages"]
        selectedAppBundleIDs = []
    }

    func applyPresetTextsNoIMessageImages() {
        applyPresetPhotosMessagesKeychainWifi()
        stripIMessageImages = true
        stripIMessageVideos = false
        preserveIMessageStickers = true
        deleteEmptyMediaMessages = true
    }

    func applyPresetLayoutAndSettingsOnly() {
        operationMode = .cleanSlate
        selectedSliceIDs = ["layout_settings", "wifi_bluetooth"]
        selectedAppBundleIDs = []
        stripIMessageImages = false
        stripIMessageVideos = false
    }

    func selectAllFilteredApps() {
        for app in filteredApps {
            selectedAppBundleIDs.insert(app.bundleId)
        }
    }

    func deselectAllFilteredApps() {
        if appSearchText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            selectedAppBundleIDs.removeAll()
        } else {
            for app in filteredApps {
                selectedAppBundleIDs.remove(app.bundleId)
            }
        }
    }

    func applyPresetAllCoreNoIMessageImages() {
        operationMode = .cleanSlate
        var set: Set<String> = [
            "photos",
            "messages",
            "wifi_bluetooth",
            "contacts",
            "call_history",
            "calendars_reminders",
            "voice_memos",
            "safari",
            "wallet",
            "layout_settings",
        ]
        if analysis?.summary.isEncrypted == true {
            set.insert("keychain")
            set.insert("health")
        }
        selectedSliceIDs = set
        selectedAppBundleIDs = []
        stripIMessageImages = true
        stripIMessageVideos = false
        preserveIMessageStickers = true
        deleteEmptyMediaMessages = true
    }

    func applyPresetPhotosAndLayoutOnly() {
        operationMode = .cleanSlate
        selectedSliceIDs = ["photos", "layout_settings", "wifi_bluetooth"]
        selectedAppBundleIDs = []
        stripIMessageImages = false
        stripIMessageVideos = false
    }

    // MARK: - Step 3 Actions

    func buildPrunedBackup() async {
        guard !selectedBackupPath.isEmpty else { return }
        if prunedOutputDir.isEmpty {
            suggestPrunedOutputPath(for: selectedBackupPath)
        }
        isBusy = true
        busyTitle = "Building Pruned Backup"
        progressPercent = 0
        errorBanner = nil
        statusMessage = "Cloning selected data and pruning Manifest.db..."
        log("Building pruned backup -> \(prunedOutputDir)", level: .info)

        defer { isBusy = false }

        do {
            var args: [String]
            if operationMode == .inPlaceShrink {
                args = [
                    "prune",
                    selectedBackupPath,
                    prunedOutputDir,
                    "--in-place-shrink",
                    "--overwrite",
                ]
                if stripIMessageImages { args.append("--strip-imessage-images") }
                if stripIMessageVideos { args.append("--strip-imessage-videos") }
                args.append(preserveIMessageStickers ? "--preserve-stickers" : "--no-preserve-stickers")
                args.append(deleteEmptyMediaMessages ? "--delete-empty-media-messages" : "--no-delete-empty-media-messages")
                args.append(preserveLayoutSettingsInPlace ? "--preserve-layout-settings" : "--no-preserve-layout-settings")
            } else {
                args = [
                    "prune",
                    selectedBackupPath,
                    prunedOutputDir,
                    "--slices", selectedSliceIDs.sorted().joined(separator: ","),
                    "--overwrite",
                ]
                if !selectedAppBundleIDs.isEmpty {
                    args += ["--apps", selectedAppBundleIDs.sorted().joined(separator: ",")]
                }
                if includePhotoThumbnails {
                    args.append("--include-thumbnails")
                }
                if selectedSliceIDs.contains("messages") {
                    if stripIMessageImages {
                        args.append("--strip-imessage-images")
                    }
                    if stripIMessageVideos {
                        args.append("--strip-imessage-videos")
                    }
                    args.append(preserveIMessageStickers ? "--preserve-stickers" : "--no-preserve-stickers")
                    args.append(deleteEmptyMediaMessages ? "--delete-empty-media-messages" : "--no-delete-empty-media-messages")
                }
            }
            var env: [String: String] = [:]
            if !backupPassword.isEmpty {
                env["SLICER_BACKUP_PASSWORD"] = backupPassword
            }
            let result: PruneOutput = try await backend.run(args: args, env: env) { [weak self] pct, msg in
                Task { @MainActor in
                    self?.progressPercent = pct
                    self?.statusMessage = msg
                }
            }
            pruneResult = result
            lastBuiltFingerprint = currentSelectionFingerprint
            restoreCompleted = false
            confirmedBackupSafe = true
            confirmedFindMyOff = false
            confirmedPhoneErased = false
            if result.mode == "in_place_shrink" || isLayoutOnlyResult {
                restoreStrategy = .keepInstalledApps
            } else {
                restoreStrategy = .eraseFirst
            }
            log(
                "Pruned backup verified! Kept \(result.keptFiles) files (\(Formatters.bytes(result.keptBytes))), " +
                "reclaimed \(Formatters.bytes(result.droppedBytes)), APFS cloned \(result.clonedBlobs) blobs.",
                level: .success
            )
            for w in result.warnings {
                log(w, level: .warning)
            }
        } catch {
            errorBanner = error.localizedDescription
            log("Prune failed: \(error.localizedDescription)", level: .error)
        }
    }

    // MARK: - Step 4 Actions

    func startRestore() async {
        guard let dev = selectedDevice else {
            errorBanner = "Connect your freshly erased iPhone via USB and click Refresh first."
            return
        }
        guard let targetDir = pruneResult?.outputDir, !targetDir.isEmpty else {
            errorBanner = "Build and verify a pruned backup in Step 3 first."
            return
        }

        isBusy = true
        busyTitle = "Restoring Pruned Backup to \(dev.deviceName)"
        progressPercent = 0
        errorBanner = nil
        restoreCompleted = false
        statusMessage = "Starting MobileBackup2 selective restore..."
        log("Restoring pruned backup \(targetDir) -> \(dev.udid)", level: .info)

        defer { isBusy = false }

        do {
            let inPlace = isInPlaceResult
            let includesLayoutSettings = pruneResult?.selectedSlices.contains("layout_settings") == true
            let hasSys = pruneResult?.hasSystemFiles == true

            // When layout_settings is explicitly included, pass RestorePreserveSettings=false
            // so iOS actually applies the backed-up Home Screen IconState.plist & Preferences!
            let systemArg: String
            let preserveSettingsArg: Bool
            let removeMissingArg: Bool
            let skipAppsArg: String

            if inPlace || isLayoutOnlyResult {
                systemArg = hasSys ? "true" : "false"
                preserveSettingsArg = !includesLayoutSettings
                removeMissingArg = false
                skipAppsArg = "true"
            } else {
                systemArg = restoreSystemFiles
                preserveSettingsArg = includesLayoutSettings ? false : restorePreserveSettings
                removeMissingArg = restoreRemoveMissing
                skipAppsArg = (pruneResult?.selectedApps.isEmpty ?? true) ? "true" : "false"
            }

            let includesPhotos = pruneResult?.selectedSlices.contains("photos") == true
            let preserveCameraRollArg = includesPhotos ? "false" : "true"

            let args = [
                "restore",
                "--udid", dev.udid,
                targetDir,
                "--system", systemArg,
                preserveSettingsArg ? "--preserve-settings" : "--no-preserve-settings",
                removeMissingArg ? "--remove-missing" : "--no-remove-missing",
                restoreCopyBackup ? "--copy-backup" : "--no-copy-backup",
                restoreReboot ? "--reboot" : "--no-reboot",
                "--skip-apps", skipAppsArg,
                "--preserve-camera-roll", preserveCameraRollArg,
            ]

            var env: [String: String] = [:]
            if !backupPassword.isEmpty {
                env["SLICER_BACKUP_PASSWORD"] = backupPassword
            }

            let _: RestoreResponse = try await backend.run(args: args, env: env) { [weak self] pct, msg in
                Task { @MainActor in
                    self?.progressPercent = pct
                    self?.statusMessage = msg
                }
            }
            restoreCompleted = true
            log("Restore completed! Watch for 'Continue with Partial Setup' on your iPhone after reboot.", level: .success)
        } catch {
            errorBanner = error.localizedDescription
            log("Restore failed: \(error.localizedDescription)", level: .error)
        }
    }
}
