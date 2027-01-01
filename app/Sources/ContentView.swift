import SwiftUI

struct ContentView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        NavigationSplitView {
            SidebarView()
                .navigationSplitViewColumnWidth(min: 235, ideal: 255, max: 290)
        } detail: {
            VStack(spacing: 0) {
                if let err = state.errorBanner {
                    ErrorBannerView(message: err) {
                        state.errorBanner = nil
                    }
                }

                Group {
                    switch state.currentStep {
                    case .connectAndBackup:
                        ConnectAndBackupView()
                    case .inspectAndSelect:
                        InspectAndSelectView()
                    case .buildAndVerify:
                        BuildAndVerifyView()
                    case .wipeAndRestore:
                        WipeAndRestoreView()
                    }
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)

                Divider()
                BottomStatusBar()
            }
        }
        .task {
            await state.refreshAll()
        }
        .sheet(isPresented: $state.showEncryptionSheet) {
            EncryptionPasswordSheet()
                .environmentObject(state)
        }
        .sheet(isPresented: $state.showPasswordPromptSheet) {
            UnlockBackupPasswordSheet()
                .environmentObject(state)
        }
    }
}

// MARK: - Sidebar

private struct SidebarView: View {
    @EnvironmentObject var state: AppState

    private var appVersion: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.3.0"
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 8) {
                    Image(systemName: "scissors.badge.ellipsis")
                        .font(.title2)
                        .foregroundStyle(.tint)
                    Text("Slim Restore")
                        .font(.headline)
                }
                Text("Selective iOS Backup Migration • v\(appVersion)")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            .padding()

            List(WizardStep.allCases, selection: $state.currentStep) { step in
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: step.icon)
                        .frame(width: 20)
                        .foregroundStyle(isCompleted(step) ? Color.green : Color.accentColor)
                        .padding(.top, 2)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(step.title)
                            .font(.subheadline.bold())
                        Text(step.subtitle)
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .lineLimit(2)
                    }
                    Spacer(minLength: 4)
                    if isCompleted(step) {
                        Image(systemName: "checkmark.circle.fill")
                            .foregroundStyle(.green)
                            .font(.caption)
                            .padding(.top, 2)
                    }
                }
                .padding(.vertical, 4)
                .tag(step)
            }
            .listStyle(.sidebar)

            Divider()

            SidebarDeviceFooter()
                .padding(12)
        }
    }

    private func isCompleted(_ step: WizardStep) -> Bool {
        switch step {
        case .connectAndBackup: return !state.selectedBackupPath.isEmpty
        case .inspectAndSelect: return state.analysis != nil
        case .buildAndVerify: return state.pruneResult?.verification.passed == true && !state.isPruneResultStale
        case .wipeAndRestore: return state.restoreCompleted
        }
    }
}

private struct SidebarDeviceFooter: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let dev = state.selectedDevice {
                Label(dev.deviceName, systemImage: "iphone")
                    .font(.caption.bold())
                    .lineLimit(1)
                Text("\(dev.modelName) • iOS \(dev.productVersion)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                HStack(spacing: 5) {
                    Circle()
                        .fill(dev.willEncrypt ? Color.green : Color.orange)
                        .frame(width: 7, height: 7)
                    Text(dev.willEncrypt ? "Encrypted Backups ON" : "Encryption OFF")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
                if let fmip = dev.findMyEnabled {
                    HStack(spacing: 5) {
                        Circle()
                            .fill(fmip ? Color.orange : Color.green)
                            .frame(width: 7, height: 7)
                        Text(fmip ? "Find My ON (turn off for Step 4)" : "Find My OFF (ready to restore)")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
            } else {
                Label("No iPhone Connected", systemImage: "cable.connector.slash")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
    }
}

// MARK: - Step 1: Back Up or Pick

private struct ConnectAndBackupView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HeaderBlock(
                    title: "Back Up Your iPhone or Choose an Existing Backup",
                    subtitle: "Keep only what matters (Photos, Messages, Keychain, Wi-Fi) and leave years of System Data & app clutter behind. Your original backup is never modified."
                )

                HowItWorksBanner()
                usbDeviceGroup
                existingBackupsGroup
            }
            .padding(24)
        }
    }

    private var usbDeviceGroup: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label("Connected iPhone (USB)", systemImage: "iphone.gen3")
                        .font(.headline)
                    Spacer()
                    Button {
                        Task { await state.refreshDevices() }
                    } label: {
                        Label("Refresh", systemImage: "arrow.clockwise")
                    }
                    .disabled(state.isBusy)
                }

                if state.devices.isEmpty {
                    HStack(spacing: 12) {
                        Image(systemName: "cable.connector")
                            .font(.title2)
                            .foregroundStyle(.secondary)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("No iPhone detected over USB")
                                .font(.subheadline.bold())
                            Text("Plug in your iPhone via USB-C, unlock the screen, and tap Trust This Computer.")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 6)
                } else {
                    ForEach(state.devices) { dev in
                        DeviceRowCard(device: dev, isSelected: state.selectedDevice?.udid == dev.udid)
                            .onTapGesture { state.selectedDeviceUDID = dev.udid }
                    }

                    if let dev = state.selectedDevice, dev.error == nil {
                        if dev.activationState == "Unactivated" {
                            Label(
                                "Your iPhone is on the Setup/Activation screen or locked after restart. Finish tapping through to the unlocked Home Screen and replug USB-C so Apple enables backup & restore services.",
                                systemImage: "exclamationmark.triangle.fill"
                            )
                            .font(.caption)
                            .foregroundStyle(.orange)
                        }

                        if state.hasLowMacSpaceForBackup, let macFree = dev.macFreeBytes {
                            Label(
                                "Low Mac disk space: \(Formatters.bytes(macFree)) free on this Mac vs ~\(Formatters.bytes(dev.usedDataBytes)) used on iPhone. Free up space or pick an external drive via Change Folder.",
                                systemImage: "externaldrive.badge.exclamationmark"
                            )
                            .font(.caption)
                            .foregroundStyle(.orange)
                        }

                        Divider()
                        HStack(spacing: 12) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Backup Destination Folder (existing backups are never overwritten)")
                                    .font(.caption.bold())
                                Text(state.backupRootPath)
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            Spacer()
                            Button("Change Folder…") {
                                if let picked = state.chooseFolder(title: "Choose Backup Root Folder", initialPath: state.backupRootPath) {
                                    state.backupRootPath = picked
                                }
                            }
                            .disabled(state.isBusy)
                        }

                        HStack(spacing: 12) {
                            Button {
                                state.showEncryptionSheet = true
                            } label: {
                                Label(
                                    dev.willEncrypt ? "Change Backup Password…" : "Enable Encrypted Backup (For Keychain & Wi-Fi)…",
                                    systemImage: dev.willEncrypt ? "lock.fill" : "lock.open"
                                )
                            }
                            .disabled(state.isBusy)

                            Spacer()

                            Button {
                                Task { await state.startFullBackup() }
                            } label: {
                                Label("Start Full Backup", systemImage: "externaldrive.badge.plus")
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(state.isBusy || dev.activationState == "Unactivated")
                        }

                        if !dev.willEncrypt {
                            Label(
                                "Encryption is currently OFF. Enable it above before backing up if you want Apple Passwords/Keychain, Wi-Fi passwords, and Health data included.",
                                systemImage: "exclamationmark.triangle.fill"
                            )
                            .font(.caption)
                            .foregroundStyle(.orange)
                        }
                    }
                }
            }
            .padding(6)
        }
    }

    private var existingBackupsGroup: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Label("Or Pick an Existing Local Backup", systemImage: "folder.fill")
                        .font(.headline)
                    Spacer()
                    Toggle("Show pruned outputs", isOn: $state.showPrunedBackupsInStep1)
                        .controlSize(.small)
                    Button("Browse Folder…") {
                        if let picked = state.chooseFolder(title: "Select an iOS Backup Folder (containing Manifest.db)", initialPath: state.backupRootPath) {
                            state.selectedBackupPath = picked
                            state.suggestPrunedOutputPath(for: picked)
                        }
                    }
                    .disabled(state.isBusy)

                    Button {
                        Task { await state.refreshLocalBackups() }
                    } label: {
                        Image(systemName: "arrow.clockwise")
                    }
                    .disabled(state.isBusy)
                }

                if state.visibleBackupsInStep1.isEmpty {
                    Text("No local backups found yet. Click Start Full Backup above or Browse Folder to select an existing backup.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    ForEach(state.visibleBackupsInStep1) { bk in
                        BackupRowView(
                            backup: bk,
                            isSelected: state.selectedBackupPath == bk.path
                        )
                        .onTapGesture {
                            state.selectedBackupPath = bk.path
                            state.suggestPrunedOutputPath(for: bk.path)
                        }
                    }
                }

                if !state.selectedBackupPath.isEmpty {
                    Divider()
                    HStack {
                        Text("Selected: \(state.selectedBackupPath)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .lineLimit(1)
                            .truncationMode(.middle)
                        Spacer()
                        Button {
                            Task { await state.analyzeSelectedBackup() }
                        } label: {
                            Label("Inspect & Choose What to Keep →", systemImage: "magnifyingglass")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(state.isBusy)
                    }
                }
            }
            .padding(6)
        }
    }
}

private struct HowItWorksBanner: View {
    var body: some View {
        GroupBox {
            HStack(spacing: 16) {
                StepCallout(num: "1", title: "Full Backup", text: "Safe copy on Mac — never altered")
                Divider().frame(height: 34)
                StepCallout(num: "2", title: "Pick Slices", text: "Keep Photos, Texts, Keychain & drop bloat")
                Divider().frame(height: 34)
                StepCallout(num: "3", title: "APFS Clone", text: "Built & audited in seconds (~0 extra space)")
                Divider().frame(height: 34)
                StepCallout(num: "4", title: "Restore", text: "Fresh phone with only what you chose")
            }
            .padding(6)
        }
    }
}

private struct StepCallout: View {
    let num: String
    let title: String
    let text: String

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Text(num)
                .font(.caption.bold())
                .foregroundStyle(.white)
                .frame(width: 20, height: 20)
                .background(Color.accentColor, in: Circle())
            VStack(alignment: .leading, spacing: 1) {
                Text(title)
                    .font(.caption.bold())
                Text(text)
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct BackupRowView: View {
    let backup: BackupSummary
    let isSelected: Bool

    var body: some View {
        HStack {
            Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
            VStack(alignment: .leading, spacing: 2) {
                HStack(spacing: 6) {
                    Text(backup.deviceName)
                        .font(.subheadline.bold())
                    Text("iOS \(backup.productVersion)")
                        .font(.caption)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(.quaternary, in: Capsule())
                    Text(backup.isPruned == true ? "Pruned Output" : "Full Backup")
                        .font(.caption2.bold())
                        .foregroundStyle(backup.isPruned == true ? .purple : .blue)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background((backup.isPruned == true ? Color.purple : Color.blue).opacity(0.12), in: Capsule())
                    if backup.isEncrypted {
                        Label("Encrypted", systemImage: "lock.fill")
                            .font(.caption2)
                            .foregroundStyle(.green)
                    } else {
                        Text("Unencrypted")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                    }
                }
                Text("\(Formatters.isoDate(backup.lastBackupDate)) • \(backup.path)")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(1)
                    .truncationMode(.middle)
            }
            Spacer()
        }
        .padding(8)
        .background(
            RoundedRectangle(cornerRadius: 8)
                .fill(isSelected ? Color.accentColor.opacity(0.12) : Color.clear)
        )
        .contentShape(Rectangle())
    }
}

private struct DeviceRowCard: View {
    let device: ConnectedDevice
    let isSelected: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Image(systemName: "iphone.gen3")
                    .font(.title2)
                    .foregroundStyle(device.error == nil ? Color.accentColor : Color.orange)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 8) {
                        Text(device.deviceName)
                            .font(.subheadline.bold())
                        Text("\(device.modelName) • iOS \(device.productVersion)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                    Text("UDID: \(device.udid)")
                        .font(.caption2.monospaced())
                        .foregroundStyle(.secondary)
                }
                Spacer()
                HStack(spacing: 6) {
                    if let fmip = device.findMyEnabled {
                        Label(fmip ? "Find My ON" : "Find My OFF", systemImage: fmip ? "location.fill" : "location.slash")
                            .font(.caption2.bold())
                            .foregroundStyle(fmip ? .orange : .green)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background((fmip ? Color.orange : Color.green).opacity(0.12), in: Capsule())
                    }
                    if device.willEncrypt {
                        Label("Encrypted", systemImage: "lock.fill")
                            .font(.caption2.bold())
                            .foregroundStyle(.green)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.green.opacity(0.12), in: Capsule())
                    } else {
                        Label("Not Encrypted", systemImage: "lock.open")
                            .font(.caption2.bold())
                            .foregroundStyle(.orange)
                            .padding(.horizontal, 7)
                            .padding(.vertical, 3)
                            .background(Color.orange.opacity(0.12), in: Capsule())
                    }
                }
            }

            if let err = device.error {
                Text(err)
                    .font(.caption)
                    .foregroundStyle(.red)
            } else if device.totalDataBytes > 0 {
                VStack(alignment: .leading, spacing: 4) {
                    ProgressView(value: device.usedFraction)
                        .tint(device.usedFraction > 0.9 ? .red : (device.usedFraction > 0.75 ? .orange : .accentColor))
                    HStack {
                        Text("Used: \(Formatters.bytes(device.usedDataBytes)) of \(Formatters.bytes(device.totalDataBytes))")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                        Spacer()
                        Text("Actual Free Space: \(Formatters.bytes(device.availableDataBytes))")
                            .font(.caption2.bold())
                            .foregroundStyle(device.usedFraction > 0.9 ? .red : .secondary)
                    }
                }
            }
        }
        .padding(10)
        .background(
            RoundedRectangle(cornerRadius: 10)
                .fill(isSelected ? Color.accentColor.opacity(0.08) : Color.secondary.opacity(0.05))
        )
    }
}

// MARK: - Step 2: Choose What to Keep

private struct InspectAndSelectView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        if let report = state.analysis {
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    HeaderBlock(
                        title: "Choose Your Goal & What to Keep",
                        subtitle: "Pick how you want to clean up your iPhone, then check the exact items you want to bring over."
                    )

                    ModeSelectorCards()

                    if state.operationMode == .inPlaceShrink {
                        InPlaceModeExplainer()
                        IMessageCleanerCard(media: report.imessageMedia)

                        GroupBox {
                            Toggle(isOn: $state.preserveLayoutSettingsInPlace) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("Preserve Home Screen app locations, folders, widgets & iOS settings")
                                        .font(.subheadline.bold())
                                    Text("Keeps app icon locations (IconState.plist), Control Center, notifications & preferences (~a few MB). Automatically excludes PosterBoard wallpapers & Focus so wallpapers never freeze.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                            .padding(6)
                        }

                        HStack {
                            Button("← Back") { state.currentStep = .connectAndBackup }
                            Spacer()
                            Button {
                                state.currentStep = .buildAndVerify
                            } label: {
                                Label("Continue to Build & Verify →", systemImage: "scissors")
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(!state.stripIMessageImages && !state.stripIMessageVideos)
                        }
                    } else {
                        CustomModeExplainer()
                        SavingsAndPresetsBox(report: report)
                        CoreSlicesBox(report: report)

                        if state.selectedSliceIDs.contains("messages") {
                            IMessageCleanerCard(media: report.imessageMedia)
                        }

                        ThirdPartyAppsBox(report: report)

                        HStack {
                            Button("← Back") { state.currentStep = .connectAndBackup }
                            Spacer()
                            Button {
                                state.currentStep = .buildAndVerify
                            } label: {
                                Label("Continue to Build & Verify →", systemImage: "scissors")
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(state.selectedSliceIDs.isEmpty && state.selectedAppBundleIDs.isEmpty)
                        }
                    }
                }
                .padding(24)
            }
        } else {
            VStack(spacing: 14) {
                Image(systemName: "magnifyingglass.circle")
                    .font(.system(size: 44))
                    .foregroundStyle(.secondary)
                Text("No Backup Analyzed Yet")
                    .font(.headline)
                Text("Go to Step 1 to connect your iPhone and take a backup, or choose an existing backup folder.")
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
                Button("Go to Step 1") { state.currentStep = .connectAndBackup }
                    .buttonStyle(.borderedProminent)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }
}

private struct ModeSelectorCards: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        HStack(spacing: 12) {
            ForEach(OperationMode.allCases) { mode in
                let isSelected = state.operationMode == mode
                Button {
                    state.operationMode = mode
                    if mode == .inPlaceShrink && !state.stripIMessageImages && !state.stripIMessageVideos {
                        state.stripIMessageImages = true
                        state.preserveIMessageStickers = true
                        state.deleteEmptyMediaMessages = true
                    }
                } label: {
                    HStack(alignment: .top, spacing: 10) {
                        Image(systemName: mode.icon)
                            .font(.title3)
                            .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
                            .padding(.top, 2)
                        VStack(alignment: .leading, spacing: 3) {
                            HStack {
                                Text(mode.title)
                                    .font(.subheadline.bold())
                                    .foregroundStyle(.primary)
                                Spacer()
                                Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                                    .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
                            }
                            Text(mode.subtitle)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                                .multilineTextAlignment(.leading)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .padding(12)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                    .background(
                        RoundedRectangle(cornerRadius: 10)
                            .fill(isSelected ? Color.accentColor.opacity(0.10) : Color.secondary.opacity(0.05))
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: 10)
                            .stroke(isSelected ? Color.accentColor : Color.secondary.opacity(0.25), lineWidth: isSelected ? 1.5 : 1)
                    )
                }
                .buttonStyle(.plain)
            }
        }
    }
}

private struct InPlaceModeExplainer: View {
    var body: some View {
        GroupBox {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "shield.checkered")
                    .foregroundStyle(.green)
                    .font(.title3)
                VStack(alignment: .leading, spacing: 2) {
                    Text("Everything else on your iPhone stays protected")
                        .font(.subheadline.bold())
                    Text("No factory wipe needed. Your Photos, installed apps, Contacts, Keychain/Passwords, Wi-Fi, Health, Safari & Wallet are automatically protected while iMessage photos/videos are shrunk to 0 bytes.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(6)
        }
    }
}

private struct CustomModeExplainer: View {
    var body: some View {
        GroupBox {
            HStack(alignment: .top, spacing: 10) {
                Image(systemName: "info.circle.fill")
                    .foregroundStyle(.blue)
                    .font(.title3)
                VStack(alignment: .leading, spacing: 2) {
                    Text("How Custom Backup Restore Works")
                        .font(.subheadline.bold())
                    Text("Checked core slices (Photos, Messages, Contacts, Keychain, etc.) are packed into one unified backup so iOS keeps them all together. Unchecked system caches & old app bloat are left behind. PosterBoard wallpapers & Focus files are automatically excluded so your wallpaper gallery never freezes.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(6)
        }
    }
}

private struct SavingsAndPresetsBox: View {
    @EnvironmentObject var state: AppState
    let report: AnalysisReport

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    VStack(alignment: .leading, spacing: 2) {
                        Text("Keeping")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text(Formatters.bytes(state.estimatedSelectedBytes))
                            .font(.title2.bold())
                            .foregroundStyle(Color.accentColor)
                    }
                    Spacer()
                    VStack(alignment: .trailing, spacing: 2) {
                        Text("Leaving Behind (Space Reclaimed)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Text(Formatters.bytes(state.estimatedReclaimedBytes))
                            .font(.title2.bold())
                            .foregroundStyle(.green)
                    }
                }

                let keepRatio = report.totalBytes > 0
                    ? Double(state.estimatedSelectedBytes) / Double(report.totalBytes)
                    : 0
                GeometryReader { geo in
                    ZStack(alignment: .leading) {
                        Capsule().fill(Color.green.opacity(0.25))
                        Capsule().fill(Color.accentColor)
                            .frame(width: max(8, geo.size.width * keepRatio))
                    }
                }
                .frame(height: 10)

                VStack(alignment: .leading, spacing: 8) {
                    Text("Quick Presets (hover any button for details):")
                        .font(.caption.bold())
                        .foregroundStyle(.secondary)

                    HStack(spacing: 8) {
                        Button("All Core Data (No iMessage Images) ★") {
                            state.applyPresetAllCoreNoIMessageImages()
                        }
                        .controlSize(.small)
                        .buttonStyle(.borderedProminent)
                        .fixedSize(horizontal: true, vertical: false)
                        .help("Recommended: keeps Photos, Messages (with ALL iMessage images stripped & stickers/texts preserved), Home Screen icon layout & safe settings (no PosterBoard/wallpaper files), Keychain, Wi-Fi/Bluetooth, Contacts, Call History, Health, Calendars, Voice Memos, Safari & Wallet. Leaves Local Notes unchecked for iCloud.")

                        Button("Photos + Messages + Keychain & Wi-Fi") {
                            state.applyPresetPhotosMessagesKeychainWifi()
                        }
                        .controlSize(.small)
                        .fixedSize(horizontal: true, vertical: false)
                        .help("Minimal clean slate: keeps Photos & Videos, full Messages (with attachments), Keychain/Passwords, Wi-Fi/Bluetooth, and Contacts while starting Settings & Apps fresh.")

                        Spacer()
                    }

                    HStack(spacing: 8) {
                        Button("Photos + Messages Only") {
                            state.applyPresetPhotosMessagesOnly()
                        }
                        .controlSize(.small)
                        .fixedSize(horizontal: true, vertical: false)
                        .help("Bare minimum: keeps only Photos & Videos and Messages; starts everything else from scratch.")

                        Button("Layout & Settings Only") {
                            state.applyPresetLayoutAndSettingsOnly()
                        }
                        .controlSize(.small)
                        .fixedSize(horizontal: true, vertical: false)
                        .help("Selects only Home Screen icon layout (IconState.plist), safe iOS preferences (excluding PosterBoard/wallpapers), and Wi-Fi/Bluetooth.")

                        Spacer()

                        Toggle("Include regenerable photo thumbnails", isOn: $state.includePhotoThumbnails)
                            .controlSize(.small)
                            .help("Off by default to save space — iOS automatically regenerates PhotoData/Thumbnails cleanly on its own.")
                            .onChange(of: state.includePhotoThumbnails) { _, _ in
                                Task { await state.analyzeSelectedBackup() }
                            }
                    }
                }
            }
            .padding(6)
        }
    }
}

private struct CoreSlicesBox: View {
    @EnvironmentObject var state: AppState
    let report: AnalysisReport

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("Core iPhone Data", systemImage: "square.grid.2x2.fill")
                        .font(.headline)
                    Spacer()
                    Text("System Bloat Excluded Automatically: \(Formatters.bytes(report.systemBloat.totalBytes)) (\(report.systemBloat.fileCount) files)")
                        .font(.caption)
                        .foregroundStyle(.green)
                }

                ForEach(report.slices) { slice in
                    let disabled = slice.requiresEncryption && !report.summary.isEncrypted
                    let isOn = Binding<Bool>(
                        get: { state.selectedSliceIDs.contains(slice.id) },
                        set: { checked in
                            if checked {
                                state.selectedSliceIDs.insert(slice.id)
                            } else {
                                state.selectedSliceIDs.remove(slice.id)
                            }
                        }
                    )

                    HStack(alignment: .top, spacing: 12) {
                        Toggle("", isOn: isOn)
                            .labelsHidden()
                            .disabled(disabled)
                            .padding(.top, 2)

                        Image(systemName: slice.icon)
                            .frame(width: 22)
                            .foregroundStyle(disabled ? Color.secondary : Color.accentColor)
                            .padding(.top, 2)

                        VStack(alignment: .leading, spacing: 2) {
                            HStack(spacing: 6) {
                                Text(slice.title)
                                    .font(.subheadline.bold())
                                    .foregroundStyle(disabled ? .secondary : .primary)
                                if slice.requiresEncryption {
                                    Label(
                                        report.summary.isEncrypted ? "Encrypted" : "Needs Encrypted Backup",
                                        systemImage: "lock.fill"
                                    )
                                    .font(.caption2)
                                    .foregroundStyle(report.summary.isEncrypted ? .green : .orange)
                                }
                            }
                            Text(slice.subtitle)
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            if !slice.notes.isEmpty {
                                Text(slice.notes)
                                    .font(.caption2)
                                    .foregroundStyle(.secondary.opacity(0.85))
                            }
                        }

                        Spacer()

                        VStack(alignment: .trailing, spacing: 2) {
                            Text(Formatters.bytes(slice.totalBytes))
                                .font(.subheadline.monospacedDigit().bold())
                            Text("\(slice.fileCount) files")
                                .font(.caption2)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .padding(.vertical, 4)
                    Divider()
                }
            }
            .padding(6)
        }
    }
}

private struct ThirdPartyAppsBox: View {
    @EnvironmentObject var state: AppState
    let report: AnalysisReport

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 8) {
                    Label("Third-Party Apps", systemImage: "app.badge.checkmark")
                        .font(.headline)
                    Text("\(state.selectedAppBundleIDs.count) / \(report.apps.count) selected")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 2)
                        .background(.quaternary, in: Capsule())
                    Spacer()
                    Button("Select All") {
                        state.selectAllFilteredApps()
                    }
                    .controlSize(.small)
                    .fixedSize(horizontal: true, vertical: false)
                    .help("Select all apps currently shown in the list below (auto-reinstalls them from the App Store with their backed-up data after restore).")
                    .disabled(state.filteredApps.isEmpty)

                    Button("Deselect All") {
                        state.deselectAllFilteredApps()
                    }
                    .controlSize(.small)
                    .fixedSize(horizontal: true, vertical: false)
                    .help("Uncheck all apps currently shown in the list below.")
                    .disabled(state.selectedAppBundleIDs.isEmpty)

                    TextField("Filter apps…", text: $state.appSearchText)
                        .textFieldStyle(.roundedBorder)
                        .frame(width: 200)
                }

                Text("Checked apps keep their saved logins & local data and auto-reinstall from the App Store on a wiped iPhone. Unchecked apps are left behind.")
                    .font(.caption2)
                    .foregroundStyle(.secondary)

                if state.filteredApps.isEmpty {
                    Text("No third-party apps found in this backup.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    LazyVStack(spacing: 0) {
                        ForEach(state.filteredApps) { app in
                            let isOn = Binding<Bool>(
                                get: { state.selectedAppBundleIDs.contains(app.bundleId) },
                                set: { checked in
                                    if checked {
                                        state.selectedAppBundleIDs.insert(app.bundleId)
                                    } else {
                                        state.selectedAppBundleIDs.remove(app.bundleId)
                                    }
                                }
                            )
                            HStack {
                                Toggle("", isOn: isOn)
                                    .labelsHidden()
                                VStack(alignment: .leading, spacing: 1) {
                                    Text(app.displayName)
                                        .font(.subheadline)
                                    Text(app.bundleId)
                                        .font(.caption2.monospaced())
                                        .foregroundStyle(.secondary)
                                }
                                Spacer()
                                Text(Formatters.bytes(app.totalBytes))
                                    .font(.caption.monospacedDigit().bold())
                                    .foregroundStyle(.secondary)
                            }
                            .padding(.vertical, 5)
                            Divider()
                        }
                    }
                }
            }
            .padding(6)
        }
    }
}

private struct IMessageCleanerCard: View {
    @EnvironmentObject var state: AppState
    let media: IMessageMediaStats?

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("iMessage Media Cleaner (Keep Texts & Stickers)", systemImage: "photo.badge.minus")
                        .font(.headline)
                    Spacer()
                    if state.estimatedIMessageMediaSavings > 0 {
                        Text("Extra Savings: \(Formatters.bytes(state.estimatedIMessageMediaSavings))")
                            .font(.caption.bold())
                            .foregroundStyle(.green)
                    }
                }

                if let im = media {
                    Text(
                        "Found \(im.totalMessages) messages • " +
                        "\(im.imageCount) images (\(Formatters.bytes(im.imageBytes))) • " +
                        "\(im.videoCount) videos (\(Formatters.bytes(im.videoBytes))) • " +
                        "\(im.stickerCount) stickers (\(Formatters.bytes(im.stickerBytes)))"
                    )
                    .font(.caption)
                    .foregroundStyle(.secondary)

                    Divider()

                    Toggle(isOn: $state.stripIMessageImages) {
                        HStack {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Delete ALL images in iMessage")
                                    .font(.subheadline.bold())
                                Text("Removes \(im.imageCount) photo attachments (\(im.imageOnlyMessages) photo-only bubbles, \(im.mixedTextImageMessages) mixed text+photo messages keep their text).")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(Formatters.bytes(im.imageBytes))
                                .font(.subheadline.monospacedDigit().bold())
                                .foregroundStyle(state.stripIMessageImages ? Color.green : Color.secondary)
                        }
                    }

                    Toggle(isOn: $state.stripIMessageVideos) {
                        HStack {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Also delete ALL videos in iMessage")
                                    .font(.subheadline.bold())
                                Text("Removes \(im.videoCount) video attachments (.mov, .mp4) from chats.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                            Spacer()
                            Text(Formatters.bytes(im.videoBytes))
                                .font(.subheadline.monospacedDigit().bold())
                                .foregroundStyle(state.stripIMessageVideos ? Color.green : Color.secondary)
                        }
                    }

                    if state.stripIMessageImages || state.stripIMessageVideos {
                        Divider()
                        Toggle(isOn: $state.preserveIMessageStickers) {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Preserve all stickers (\(im.stickerCount) stickers, \(Formatters.bytes(im.stickerBytes)))")
                                    .font(.caption.bold())
                                Text("Protects Memoji, custom stickers, sticker packs, placed stickers, and StickerCache.")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }

                        Toggle(isOn: $state.deleteEmptyMediaMessages) {
                            VStack(alignment: .leading, spacing: 1) {
                                Text("Delete empty image-only message bubbles")
                                    .font(.caption.bold())
                                Text("Removes pure photo-only bubbles cleanly from sms.db so chats stay spotless; messages that also contain text keep their text.")
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                } else {
                    Text("No sms.db attachment stats available in this backup.")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
            }
            .padding(6)
        }
    }
}

// MARK: - Step 3: Build & Verify

private struct BuildAndVerifyView: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HeaderBlock(
                    title: "Build & Verify Your Custom Backup",
                    subtitle: "Creates an isolated copy using macOS APFS cloning (nearly instant, ~0 extra disk space), re-encrypts Manifest.db, and runs an integrity audit before touching your iPhone."
                )

                if state.isPruneResultStale {
                    StaleBuildBanner(actionTitle: "Rebuild Now") {
                        Task { await state.buildPrunedBackup() }
                    }
                }

                BuildSummaryCard()

                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Source Backup (Never Modified)")
                                    .font(.caption.bold())
                                Text(state.selectedBackupPath.isEmpty ? "None selected" : state.selectedBackupPath)
                                    .font(.caption.monospaced())
                                    .foregroundStyle(.secondary)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            Spacer()
                        }

                        Divider()

                        HStack {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Pruned Output Directory")
                                    .font(.caption.bold())
                                TextField("Output path", text: $state.prunedOutputDir)
                                    .textFieldStyle(.roundedBorder)
                                    .font(.caption.monospaced())
                            }
                            Button("Browse…") {
                                if let picked = state.chooseFolder(title: "Choose Parent Folder for Pruned Backup") {
                                    let udid = URL(fileURLWithPath: state.selectedBackupPath).lastPathComponent
                                    state.prunedOutputDir = URL(fileURLWithPath: picked)
                                        .appendingPathComponent(udid.isEmpty ? "pruned-backup" : udid).path
                                }
                            }
                        }

                        HStack {
                            Spacer()
                            Button {
                                Task { await state.buildPrunedBackup() }
                            } label: {
                                Label(
                                    state.operationMode == .inPlaceShrink
                                        ? "Build & Verify In-Place Shrink Backup"
                                        : "Build & Verify Custom Backup",
                                    systemImage: "scissors"
                                )
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(
                                state.isBusy
                                    || state.selectedBackupPath.isEmpty
                                    || (state.operationMode == .inPlaceShrink
                                        ? (!state.stripIMessageImages && !state.stripIMessageVideos)
                                        : (state.selectedSliceIDs.isEmpty && state.selectedAppBundleIDs.isEmpty))
                            )
                        }
                    }
                    .padding(6)
                }

                if let res = state.pruneResult {
                    VerificationResultCard(res: res)

                    HStack {
                        Button("← Adjust Selections") { state.currentStep = .inspectAndSelect }
                        Spacer()
                        Button {
                            state.currentStep = .wipeAndRestore
                        } label: {
                            Label("Proceed to Restore →", systemImage: "arrow.clockwise.icloud")
                        }
                        .buttonStyle(.borderedProminent)
                        .disabled(!res.verification.passed || state.isPruneResultStale)
                    }
                }
            }
            .padding(24)
        }
    }
}

private struct BuildSummaryCard: View {
    @EnvironmentObject var state: AppState

    private var inPlaceKeepingDetail: String {
        let base = "All iMessage texts & stickers, Contacts, Keychain/Passwords, Wi-Fi, Health, Safari & Wallet"
        let extra = state.preserveLayoutSettingsInPlace ? ", plus Home Screen icon layout & safe iOS settings" : ""
        return base + extra + "."
    }

    private var inPlaceShrinkingDetail: String {
        var items: [String] = []
        if state.stripIMessageImages { items.append("All iMessage images") }
        if state.stripIMessageVideos { items.append("All iMessage videos") }
        let suffix = state.deleteEmptyMediaMessages ? " (removing empty photo bubbles cleanly)." : "."
        return items.joined(separator: " + ") + suffix
    }

    private var customKeepingDetail: String {
        let slicesText = state.selectedSliceTitles.isEmpty
            ? "No core slices"
            : state.selectedSliceTitles.joined(separator: ", ")
        let appsText = state.selectedAppBundleIDs.isEmpty
            ? ""
            : " + \(state.selectedAppBundleIDs.count) selected third-party app(s)"
        var mediaParts: [String] = []
        if state.stripIMessageImages { mediaParts.append("images") }
        if state.stripIMessageVideos { mediaParts.append("videos") }
        let mediaText = (state.selectedSliceIDs.contains("messages") && !mediaParts.isEmpty)
            ? " (with iMessage \(mediaParts.joined(separator: " & ")) stripped)"
            : ""
        return slicesText + appsText + mediaText + "."
    }

    private var customLeavingDetail: String {
        "System Data bloat, caches, unselected apps, PosterBoard/wallpaper caches, and \(Formatters.bytes(state.estimatedReclaimedBytes)) of storage."
    }

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                Label("What This Build Will Do", systemImage: "doc.text.magnifyingglass")
                    .font(.headline)

                if state.operationMode == .inPlaceShrink {
                    SummaryBullet(
                        icon: "checkmark.circle.fill",
                        color: .green,
                        title: "Keeping:",
                        detail: inPlaceKeepingDetail
                    )
                    SummaryBullet(
                        icon: "scissors",
                        color: .orange,
                        title: "Shrinking to 0 bytes:",
                        detail: inPlaceShrinkingDetail
                    )
                } else {
                    SummaryBullet(
                        icon: "checkmark.circle.fill",
                        color: .green,
                        title: "Keeping:",
                        detail: customKeepingDetail
                    )
                    SummaryBullet(
                        icon: "scissors",
                        color: .orange,
                        title: "Leaving behind:",
                        detail: customLeavingDetail
                    )
                }

                SummaryBullet(
                    icon: "lock.shield.fill",
                    color: .blue,
                    title: "Safety:",
                    detail: "Your original backup stays 100% untouched on disk."
                )
            }
            .padding(6)
        }
    }
}

private struct SummaryBullet: View {
    let icon: String
    let color: Color
    let title: String
    let detail: String

    var body: some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: icon)
                .foregroundStyle(color)
                .frame(width: 18)
                .padding(.top, 1)
            Text("**\(title)** \(detail)")
                .font(.caption)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

private struct VerificationResultCard: View {
    let res: PruneOutput

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 12) {
                HStack {
                    Image(systemName: res.verification.passed ? "checkmark.seal.fill" : "xmark.octagon.fill")
                        .font(.title2)
                        .foregroundStyle(res.verification.passed ? .green : .red)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(res.verification.passed ? "Integrity Verification Passed" : "Verification Failed")
                            .font(.headline)
                        Text(
                            res.mode == "in_place_shrink"
                                ? "In-Place No-Wipe Patch • \(res.zeroedBlobs ?? 0) files shrunk to 0 bytes • Reclaims \(Formatters.bytes(res.droppedBytes)) on iPhone • Total payload: \(Formatters.bytes(res.keptBytes))"
                                : "Kept \(res.keptFiles) files (\(Formatters.bytes(res.keptBytes))) • Reclaimed \(Formatters.bytes(res.droppedBytes)) • APFS Cloned: \(res.clonedBlobs)"
                        )
                        .font(.caption)
                        .foregroundStyle(.secondary)
                    }
                    Spacer()
                }

                Divider()

                ForEach(res.verification.checks) { check in
                    HStack(spacing: 8) {
                        Image(systemName: check.passed ? "checkmark.circle.fill" : "xmark.circle.fill")
                            .foregroundStyle(check.passed ? .green : .red)
                        Text(check.name)
                            .font(.subheadline.bold())
                        Spacer()
                        Text(check.detail)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }

                if let msgClean = res.messageCleanSummary {
                    Divider()
                    HStack(alignment: .top, spacing: 8) {
                        Image(systemName: "sparkles")
                            .foregroundStyle(Color.accentColor)
                        VStack(alignment: .leading, spacing: 2) {
                            Text("iMessage Media Cleaned (sms.db Re-Encrypted & Verified)")
                                .font(.subheadline.bold())
                            Text("Deleted \(msgClean.deletedImages) image(s), \(msgClean.deletedVideos) video(s), and \(msgClean.deletedEmptyMessages) empty photo bubble(s) • Preserved \(msgClean.preservedStickers) sticker(s) and \(msgClean.updatedMixedMessages) text+photo message(s) • Saved \(Formatters.bytes(msgClean.reclaimedBytes))")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                        }
                    }
                }

                if !res.warnings.isEmpty {
                    Divider()
                    ForEach(res.warnings, id: \.self) { warning in
                        Label(warning, systemImage: "exclamationmark.triangle.fill")
                            .font(.caption)
                            .foregroundStyle(.orange)
                    }
                }
            }
            .padding(6)
        }
    }
}

private struct StaleBuildBanner: View {
    let actionTitle: String
    let action: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
            Text("You changed your selections since the last build. Rebuild before restoring so your latest choices are included.")
                .font(.caption.bold())
            Spacer()
            Button(actionTitle, action: action)
                .controlSize(.small)
                .buttonStyle(.borderedProminent)
        }
        .padding(10)
        .background(Color.orange.opacity(0.14), in: RoundedRectangle(cornerRadius: 8))
    }
}

// MARK: - Step 4: Restore to iPhone

private struct WipeAndRestoreView: View {
    @EnvironmentObject var state: AppState
    @State private var showStolenDeviceTip = false

    var canRestore: Bool {
        let checklistOK = state.isNoWipeRestore
            ? (state.confirmedBackupSafe && state.confirmedFindMyOff)
            : (state.confirmedBackupSafe && state.confirmedPhoneErased && state.confirmedFindMyOff)
        return !state.isBusy
            && state.selectedDevice != nil
            && state.isDeviceUnlockedAndActivated
            && state.isIOSVersionCompatible
            && (state.isFindMyOffOnDevice != false)
            && state.pruneResult?.verification.passed == true
            && !state.isPruneResultStale
            && checklistOK
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 20) {
                HeaderBlock(
                    title: state.isInPlaceResult
                        ? "Apply Quick iMessage Shrink (No Wipe)"
                        : (state.isNoWipeRestore
                            ? "Restore Selected Slices (No Wipe)"
                            : "Erase iPhone & Restore Selected Data"),
                    subtitle: state.isInPlaceResult
                        ? "No factory erase needed. Streams only your cleaned sms.db, 0-byte image overwrites, and protected core slices over USB."
                        : (state.isNoWipeRestore
                            ? "No factory erase needed. Streams all selected core slices in one unified pass while leaving installed third-party apps untouched."
                            : "Erase your iPhone first for a completely clean OS & wallpaper database, then stream your verified custom backup over USB.")
                )

                if state.isPruneResultStale {
                    StaleBuildBanner(actionTitle: "Go to Step 3") {
                        state.currentStep = .buildAndVerify
                    }
                }

                // Restore Style Switcher (for Custom Backup Restore builds)
                if !state.isInPlaceResult && !state.isLayoutOnlyResult {
                    RestoreStrategyCard()
                }

                // Live Pre-Flight Device Readiness
                DeviceReadinessCard(showStolenDeviceTip: $showStolenDeviceTip)

                // Safety Confirmation Checklist
                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        Label("Confirm Before Starting", systemImage: "checklist")
                            .font(.headline)

                        Toggle(isOn: $state.confirmedBackupSafe) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("1. My original full backup is safe and untouched")
                                    .font(.subheadline.bold())
                                Text(state.selectedBackupPath)
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(.secondary)
                            }
                        }

                        if !state.isNoWipeRestore {
                            Toggle(isOn: $state.confirmedPhoneErased) {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text("2. I erased my iPhone (Settings → General → Transfer or Reset → Erase All Content and Settings) and reached the fresh Home Screen")
                                        .font(.subheadline.bold())
                                    Text("During Hello setup, skip transferring/restoring a backup and skip signing into Apple Account for now so Find My stays off.")
                                        .font(.caption)
                                        .foregroundStyle(.secondary)
                                }
                            }
                        }

                        Toggle(isOn: $state.confirmedFindMyOff) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(
                                    state.isNoWipeRestore
                                        ? "2. Find My iPhone is temporarily turned OFF"
                                        : "3. Find My iPhone is temporarily turned OFF (or not signed into Apple Account yet)"
                                )
                                .font(.subheadline.bold())
                                Text("Apple requires Find My off during USB restores. Turn it back on right after reboot.")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                    }
                    .padding(6)
                }

                // Target Device & Restore Button
                GroupBox {
                    VStack(alignment: .leading, spacing: 12) {
                        HStack {
                            Label("Target iPhone", systemImage: "iphone.gen3")
                                .font(.headline)
                            Spacer()
                            Button {
                                Task { await state.refreshDevices() }
                            } label: {
                                Label("Refresh USB", systemImage: "arrow.clockwise")
                            }
                            .disabled(state.isBusy)
                        }

                        if let dev = state.selectedDevice {
                            DeviceRowCard(device: dev, isSelected: true)
                        } else {
                            Text("Plug in your iPhone via USB-C, unlock it, tap Trust, and click Refresh USB.")
                                .font(.caption)
                                .foregroundStyle(.orange)
                        }

                        DisclosureGroup("Advanced Protocol Options (Auto-Configured)", isExpanded: $state.showAdvancedRestoreFlags) {
                            VStack(alignment: .leading, spacing: 8) {
                                Picker("RestoreSystemFiles (Keychain & Wi-Fi):", selection: $state.restoreSystemFiles) {
                                    Text("Auto (Enabled when encrypted / Keychain or Wi-Fi included)").tag("auto")
                                    Text("Force Enabled (--system true)").tag("true")
                                    Text("Force Disabled (--system false)").tag("false")
                                }
                                Toggle("RestorePreserveSettings (keep fresh OS defaults for unbacked settings)", isOn: $state.restorePreserveSettings)
                                Toggle("RemoveItemsNotRestored (leave OFF for partial restore)", isOn: $state.restoreRemoveMissing)
                                Toggle("Copy backup before restore (leave OFF to save disk space)", isOn: $state.restoreCopyBackup)
                                Toggle("Reboot iPhone automatically after restore", isOn: $state.restoreReboot)
                            }
                            .font(.caption)
                            .padding(.top, 6)
                        }

                        Divider()

                        HStack {
                            if let res = state.pruneResult {
                                Text("Ready to stream \(Formatters.bytes(res.keptBytes)) (\(res.keptFiles) files)")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            } else {
                                Text("Build a custom backup in Step 3 first.")
                                    .font(.caption)
                                    .foregroundStyle(.orange)
                            }
                            Spacer()
                            Button {
                                Task { await state.startRestore() }
                            } label: {
                                Label(
                                    state.isInPlaceResult
                                        ? "Apply Quick iMessage Shrink (No Wipe)"
                                        : (state.isNoWipeRestore
                                            ? "Restore Selected Slices (No Wipe)"
                                            : "Restore Selected Data to iPhone"),
                                    systemImage: "arrow.down.to.line.compact"
                                )
                            }
                            .buttonStyle(.borderedProminent)
                            .disabled(!canRestore)
                        }
                    }
                    .padding(6)
                }

                PostRebootGuideCard(completed: state.restoreCompleted)
            }
            .padding(24)
        }
    }
}

private struct RestoreStrategyCard: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                Text("Restore Style")
                    .font(.headline)
                HStack(spacing: 12) {
                    ForEach(RestoreStrategy.allCases) { strategy in
                        let isSelected = state.restoreStrategy == strategy
                        Button {
                            state.restoreStrategy = strategy
                        } label: {
                            VStack(alignment: .leading, spacing: 4) {
                                HStack {
                                    Text(strategy.title)
                                        .font(.caption.bold())
                                        .foregroundStyle(.primary)
                                        .multilineTextAlignment(.leading)
                                    Spacer()
                                    Image(systemName: isSelected ? "checkmark.circle.fill" : "circle")
                                        .foregroundStyle(isSelected ? Color.accentColor : Color.secondary)
                                }
                                Text(strategy.subtitle)
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                    .multilineTextAlignment(.leading)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            .padding(10)
                            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                            .background(
                                RoundedRectangle(cornerRadius: 8)
                                    .fill(isSelected ? Color.accentColor.opacity(0.10) : Color.secondary.opacity(0.05))
                            )
                            .overlay(
                                RoundedRectangle(cornerRadius: 8)
                                    .stroke(isSelected ? Color.accentColor : Color.secondary.opacity(0.25), lineWidth: isSelected ? 1.5 : 1)
                            )
                        }
                        .buttonStyle(.plain)
                    }
                }
            }
            .padding(6)
        }
    }
}

private struct DeviceReadinessCard: View {
    @EnvironmentObject var state: AppState
    @Binding var showStolenDeviceTip: Bool

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                HStack {
                    Label("Live Device Readiness Checks", systemImage: "stethoscope")
                        .font(.headline)
                    Spacer()
                    Button("Re-check") {
                        Task { await state.refreshDevices() }
                    }
                    .controlSize(.small)
                    .disabled(state.isBusy)
                }

                ReadinessRow(
                    title: "iPhone Connected & Unlocked",
                    passed: state.isDeviceUnlockedAndActivated,
                    detail: state.selectedDevice == nil
                        ? "Plug in via USB-C and click Re-check"
                        : (state.selectedDevice?.activationState == "Unactivated"
                            ? "Finish Setup/Activation screen to Home Screen and replug USB-C"
                            : (state.selectedDevice?.error ?? "Connected and ready"))
                )

                let backupVer = state.analysis?.summary.productVersion ?? state.selectedBackupSummary?.productVersion ?? "?"
                let devVer = state.selectedDevice?.productVersion ?? "?"
                ReadinessRow(
                    title: "iOS Version Compatible",
                    passed: state.isIOSVersionCompatible,
                    detail: state.selectedDevice == nil
                        ? "Waiting for iPhone"
                        : (state.isIOSVersionCompatible
                            ? "iPhone iOS \(devVer) ≥ Backup iOS \(backupVer)"
                            : "Update iPhone to iOS \(backupVer)+ before restoring")
                )

                let findMyOK = state.isFindMyOffOnDevice == true
                let findMyUnknown = state.isFindMyOffOnDevice == nil
                ReadinessRow(
                    title: "Find My iPhone Turned OFF",
                    passed: findMyOK,
                    isWarningOnly: findMyUnknown,
                    detail: findMyUnknown
                        ? "Connect unlocked iPhone to check Find My status"
                        : (findMyOK
                            ? "Find My is OFF — ready to restore"
                            : "Find My is ON — turn it off in Settings → [Your Name] → Find My")
                )

                if state.isFindMyOffOnDevice == false {
                    DisclosureGroup("Locked by Stolen Device Protection?", isExpanded: $showStolenDeviceTip) {
                        Text("Go to Settings → Face ID & Passcode → Stolen Device Protection → toggle OFF (at home it turns off right away; otherwise wait out the 1-hour security delay), then turn off Find My iPhone and click Re-check.")
                            .font(.caption2)
                            .foregroundStyle(.secondary)
                            .padding(.top, 4)
                    }
                    .font(.caption.bold())
                }

                ReadinessRow(
                    title: "Custom Backup Built & Verified",
                    passed: state.pruneResult?.verification.passed == true && !state.isPruneResultStale,
                    detail: state.isPruneResultStale
                        ? "Selections changed — rebuild in Step 3"
                        : (state.pruneResult?.verification.passed == true ? "All integrity checks passed" : "Run Step 3 first")
                )
            }
            .padding(6)
        }
    }
}

private struct ReadinessRow: View {
    let title: String
    let passed: Bool
    var isWarningOnly: Bool = false
    let detail: String

    var body: some View {
        HStack(spacing: 8) {
            Image(systemName: passed ? "checkmark.circle.fill" : (isWarningOnly ? "questionmark.circle.fill" : "xmark.circle.fill"))
                .foregroundStyle(passed ? .green : (isWarningOnly ? .orange : .red))
            Text(title)
                .font(.subheadline.bold())
            Spacer()
            Text(detail)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .multilineTextAlignment(.trailing)
        }
    }
}

private struct PostRebootGuideCard: View {
    let completed: Bool

    var body: some View {
        GroupBox {
            HStack(alignment: .top, spacing: 12) {
                Image(systemName: completed ? "checkmark.circle.fill" : "info.circle.fill")
                    .font(.title2)
                    .foregroundStyle(completed ? .green : .blue)
                VStack(alignment: .leading, spacing: 6) {
                    Text(completed ? "Restore Stream Complete — Finish Setup on Your iPhone!" : "What to Expect After Your iPhone Reboots (iOS 17.2–27)")
                        .font(.headline)
                    Text("1. If iOS shows a **Partial Setup** screen with a big blue *Erase and Start Over* button, tap the smaller **Continue with Partial Setup** link underneath instead.")
                        .font(.subheadline)
                    Text("2. Once on the Home Screen, check Photos, Messages, and **Settings → Wallpaper → Add New Wallpaper**.")
                        .font(.subheadline)
                    Text("3. Sign back into your Apple Account (syncs iCloud Notes) and turn **Find My iPhone** + **Stolen Device Protection** right back ON.")
                        .font(.subheadline.bold())
                }
            }
            .padding(6)
        }
    }
}

// MARK: - Sheets & Chrome

private struct EncryptionPasswordSheet: View {
    @EnvironmentObject var state: AppState
    @State private var oldPassword = ""
    @State private var newPassword = ""
    @State private var confirmPassword = ""
    @State private var localError: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Text("Enable Encrypted Local Backups")
                .font(.headline)
            Text("Apple requires encrypted local backups to include Keychain, Apple Passwords, Wi-Fi passwords, and Health data. Your iPhone will prompt for its screen passcode to confirm.")
                .font(.caption)
                .foregroundStyle(.secondary)

            if state.selectedDevice?.willEncrypt == true {
                SecureField("Current Backup Password", text: $oldPassword)
            }
            SecureField("New Backup Password", text: $newPassword)
            SecureField("Confirm Backup Password", text: $confirmPassword)

            if let err = localError {
                Text(err).font(.caption).foregroundStyle(.red)
            }

            HStack {
                Button("Cancel") { state.showEncryptionSheet = false }
                Spacer()
                Button("Apply on iPhone") {
                    guard !newPassword.isEmpty else {
                        localError = "Enter a non-empty password."
                        return
                    }
                    guard newPassword == confirmPassword else {
                        localError = "Passwords do not match."
                        return
                    }
                    localError = nil
                    Task { await state.enableEncryption(newPassword: newPassword, oldPassword: oldPassword) }
                }
                .buttonStyle(.borderedProminent)
                .disabled(state.isBusy)
            }
        }
        .padding(20)
        .frame(width: 420)
    }
}

private struct UnlockBackupPasswordSheet: View {
    @EnvironmentObject var state: AppState
    @State private var enteredPassword = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            Label("Encrypted Backup Password", systemImage: "lock.fill")
                .font(.headline)
            Text("Enter your local backup password to unlock BackupKeyBag and inspect Manifest.db. The password stays in memory only and is never written to disk.")
                .font(.caption)
                .foregroundStyle(.secondary)

            SecureField("Backup Password", text: $enteredPassword)
                .onSubmit { submit() }

            if let err = state.passwordPromptError {
                Text(err).font(.caption).foregroundStyle(.red)
            }

            HStack {
                Button("Cancel") { state.showPasswordPromptSheet = false }
                Spacer()
                Button("Unlock & Analyze") { submit() }
                    .buttonStyle(.borderedProminent)
                    .disabled(enteredPassword.isEmpty || state.isBusy)
            }
        }
        .padding(20)
        .frame(width: 400)
        .onAppear {
            enteredPassword = state.backupPassword
        }
    }

    private func submit() {
        state.backupPassword = enteredPassword
        Task { await state.analyzeSelectedBackup() }
    }
}

private struct HeaderBlock: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(title)
                .font(.title2.bold())
            Text(subtitle)
                .font(.subheadline)
                .foregroundStyle(.secondary)
        }
    }
}

private struct ErrorBannerView: View {
    let message: String
    let dismiss: () -> Void

    var body: some View {
        HStack(spacing: 10) {
            Image(systemName: "exclamationmark.octagon.fill")
                .foregroundStyle(.red)
            Text(message)
                .font(.caption)
                .textSelection(.enabled)
            Spacer()
            Button("Dismiss", action: dismiss)
                .controlSize(.small)
        }
        .padding(10)
        .background(Color.red.opacity(0.12))
    }
}

private struct BottomStatusBar: View {
    @EnvironmentObject var state: AppState

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if state.isBusy {
                    ProgressView(value: state.progressPercent > 0 ? state.progressPercent : nil, total: 100)
                        .frame(width: 140)
                    Text("\(state.busyTitle): \(state.statusMessage)")
                        .font(.caption)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    Spacer()
                    Button("Cancel") { state.cancelActiveOperation() }
                        .controlSize(.small)
                } else {
                    Circle().fill(Color.green).frame(width: 7, height: 7)
                    Text(state.statusMessage)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .lineLimit(1)
                    Spacer()
                }

                Button {
                    state.showLogs.toggle()
                } label: {
                    Label("Logs (\(state.logs.count))", systemImage: state.showLogs ? "chevron.down" : "chevron.up")
                }
                .buttonStyle(.borderless)
                .font(.caption)
            }
            .padding(.horizontal, 14)
            .padding(.vertical, 8)

            if state.showLogs {
                Divider()
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 3) {
                        ForEach(state.logs.reversed()) { entry in
                            HStack(alignment: .top, spacing: 8) {
                                Text(entry.timestamp, style: .time)
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(.secondary)
                                Text(entry.message)
                                    .font(.caption2.monospaced())
                                    .foregroundStyle(color(for: entry.level))
                                    .textSelection(.enabled)
                            }
                        }
                    }
                    .padding(10)
                }
                .frame(height: 140)
                .background(Color(nsColor: .textBackgroundColor))
            }
        }
    }

    private func color(for level: LogEntry.Level) -> Color {
        switch level {
        case .info: return .primary
        case .success: return .green
        case .warning: return .orange
        case .error: return .red
        }
    }
}
